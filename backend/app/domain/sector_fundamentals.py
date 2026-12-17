"""Pure-domain point-in-time sector & industry SEC fundamental aggregates (zero I/O).

Computes cap-weighted/aggregate trailing fundamentals across a sector or industry basket strictly
using SEC EDGAR `financial_facts` with `filed <= day` and split-adjusted `daily_bars` (`<= day`):
- `SECTOR_PE:<SYM>`: sum(MarketCap) / sum(TTM Net Income)  [ratio]
- `SECTOR_DEBT_EQUITY:<SYM>`: sum(Total Debt) / sum(Stockholders' Equity)  [ratio]
- `SECTOR_NET_DEBT_EBITDA:<SYM>`: sum(Net Debt) / sum(TTM EBITDA)  [ratio]
- `SECTOR_GROSS_MARGIN:<SYM>`: sum(TTM Gross Profit) / sum(TTM Revenue) * 100  [%]

Invariants:
- Strictly pure Python (stdlib + pure domain helpers, zero I/O, zero pandas/numpy).
- Zero lookahead: every filing checkpoint includes only facts with `filed <= fd`, and each trading
  day `d` consumes only checkpoints with `fd <= d` and bars with `bar.date <= d` (lag <= 5d).
- Coverage gate (`>= 70%` of constituents by default): days below coverage or with non-positive
  aggregate denominator are omitted (never zero-filled or forward-filled past staleness).
- Historical survivor-bias warning MUST be surfaced by callers whenever these series are backtested.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right, insort
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from app.domain import edgar_facts as ef
from app.domain import share_basis as sb
from app.domain import valuation as val
from app.domain.bars import Bar
from app.domain.market import Series

SectorFundamentalMetric = Literal["pe", "debt_equity", "net_debt_ebitda", "gross_margin"]

METRIC_PREFIX_TO_KEY: dict[str, SectorFundamentalMetric] = {
    "SECTOR_PE:": "pe",
    "SECTOR_DEBT_EQUITY:": "debt_equity",
    "SECTOR_NET_DEBT_EBITDA:": "net_debt_ebitda",
    "SECTOR_GROSS_MARGIN:": "gross_margin",
}
SECTOR_FUNDAMENTAL_PREFIXES: tuple[str, ...] = tuple(METRIC_PREFIX_TO_KEY.keys())

MIN_COVERAGE_RATIO = 0.70
MAX_BAR_LAG_DAYS = 5
MAX_STATEMENT_STALE_DAYS = val.MAX_STATEMENT_STALE_DAYS
COVER_PAGE_SHARES_CONCEPT = ef.COVER_PAGE_SHARES_CONCEPT

ALL_SECTOR_METRICS: frozenset[SectorFundamentalMetric] = frozenset(
    {"pe", "debt_equity", "net_debt_ebitda", "gross_margin"}
)

_INCOME_BASE_CONCEPTS: frozenset[str] = frozenset(
    {
        *ef.REVENUE_CONCEPTS,
        *(c for pair in ef.REVENUE_COMPOSITE_PAIRS for c in pair),
        *ef.REVENUE_LAST_RESORT_CONCEPTS,
        *ef.FINANCIAL_INDICATOR_CONCEPTS,
        *ef.NET_INCOME_CONCEPTS,
        *ef.DILUTED_SHARES_CONCEPTS,
        *ef.DILUTED_EPS_CONCEPTS,
    }
)
_BALANCE_DEBT_EQUITY_CONCEPTS: frozenset[str] = frozenset(
    {
        *ef.EQUITY_CONCEPTS,
        *ef.CASH_AND_ST_CONCEPTS,
        *ef.CASH_CONCEPTS,
        *ef.ST_INVESTMENTS_CONCEPTS,
        *ef.LT_DEBT_NONCURRENT_CONCEPTS,
        *ef.LT_DEBT_TOTAL_CONCEPTS,
        *ef.ST_DEBT_CONCEPTS,
        *ef.TOTAL_DEBT_FALLBACK_CONCEPTS,
    }
)
_RELEVANT_CONCEPTS: frozenset[str] = ef.SECTOR_FUNDAMENTAL_CONCEPTS


def concepts_for_metrics(metrics: frozenset[SectorFundamentalMetric]) -> frozenset[str]:
    """Return the exact lossless SEC XBRL concept subset needed to compute `metrics`."""
    if not metrics:
        return frozenset()
    else:
        pass
    out: set[str] = set()
    need_pe = "pe" in metrics
    need_de = "debt_equity" in metrics
    need_nde = "net_debt_ebitda" in metrics
    need_gm = "gross_margin" in metrics
    if need_pe or need_nde or need_gm:
        out.update(_INCOME_BASE_CONCEPTS)
    else:
        pass
    if need_pe:
        out.add(COVER_PAGE_SHARES_CONCEPT)
    else:
        pass
    if need_gm:
        out.update(ef.COST_OF_REVENUE_CONCEPTS)
        out.update(ef.GROSS_PROFIT_CONCEPTS)
    else:
        pass
    if need_nde:
        out.update(ef.OPERATING_INCOME_CONCEPTS)
        out.update(ef.DA_CONCEPTS)
    else:
        pass
    if need_de or need_nde:
        out.update(_BALANCE_DEBT_EQUITY_CONCEPTS)
    else:
        pass
    return frozenset(out)


SURVIVOR_BIAS_WARNING = (
    "板块/行业聚合基本面基于当前成分名单与 SEC EDGAR 历史申报点时回算（≥70% 覆盖门禁），"
    "历史区间存在成分幸存者偏差（不含已退市或已被移出的历史成分股）"
)


@dataclass(frozen=True, slots=True)
class _SymbolFilingSnapshot:
    filed: str
    inc_period_end: date | None
    ttm_revenue: float | None
    ttm_gross_profit: float | None
    ttm_net_income: float | None
    ttm_ebitda: float | None
    shares_period_end: date | None
    adj_shares: float | None
    bs_period_end: date | None
    total_debt: float | None
    net_debt: float | None
    total_equity: float | None
    inc_ord: int = -(10**9)
    shares_ord: int = -(10**9)
    bs_ord: int = -(10**9)


def parse_sector_fundamental_key(
    reading: str,
) -> tuple[SectorFundamentalMetric, str] | None:
    """Parse `SECTOR_PE:SMH` -> `('pe', 'SMH')`, or `None` if not a sector fundamental key."""
    cleaned = reading.strip()
    for prefix, metric in METRIC_PREFIX_TO_KEY.items():
        if cleaned.startswith(prefix):
            sym = cleaned[len(prefix) :].strip().upper()
            if sym:
                return metric, sym
            else:
                return None
        else:
            pass
    return None


def _parse_day(raw: object) -> date | None:
    if not isinstance(raw, str) or len(raw) < 10:
        return None
    else:
        pass
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _finite_num(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    else:
        pass
    num = float(raw)
    return num if math.isfinite(num) else None


def _finite_pos(raw: object) -> float | None:
    num = _finite_num(raw)
    if num is not None and num > 0.0:
        return num
    else:
        return None


def _ttm_4q_sum(rows: Sequence[Mapping[str, object]], key: str) -> tuple[float, date] | None:
    """Strict 4-consecutive-quarter sum returning `(total, latest_period_end)`."""
    if len(rows) < 4:
        return None
    else:
        pass
    last4 = rows[-4:]
    if not val._is_consecutive_4q(last4):
        return None
    else:
        pass
    latest_end = _parse_day(last4[-1].get("date"))
    if latest_end is None:
        return None
    else:
        pass
    vals: list[float] = []
    for row in last4:
        cand = _finite_num(row.get(key))
        if cand is None:
            return None
        else:
            vals.append(cand)
    total = math.fsum(vals)
    if math.isfinite(total):
        return total, latest_end
    else:
        return None


def _cover_page_shares_from_candidates(
    all_cover_candidates: Sequence[tuple[date, str, str, float]],
    filed_dt: date,
    basis: sb.ShareBasisReport,
) -> tuple[float, date] | None:
    """Latest non-ambiguous cover-page share count strictly known by `filed_dt`."""
    candidates = [
        item
        for item in all_cover_candidates
        if item[0] <= filed_dt and not sb.is_filing_blocked_by_conflict(item[1], basis)
    ]
    if not candidates:
        return None
    else:
        pass
    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    latest_end, latest_filed, latest_accn, _ = candidates[-1]
    same_bucket = [
        item[3]
        for item in candidates
        if item[0] == latest_end and item[1] == latest_filed and item[2] == latest_accn
    ]
    if len(set(same_bucket)) != 1:
        return None
    else:
        pass
    factor = sb.factor_for_filing(latest_filed, basis.events)
    adj_shares = same_bucket[0] * factor
    if math.isfinite(adj_shares) and adj_shares > 0.0:
        return adj_shares, latest_end
    else:
        return None


class _IncInstantGroup:
    """O(1)-per-fact incremental mirror of `edgar_facts._select_instant_series`."""

    __slots__ = ("ranks", "best", "pts", "sorted_dates")

    def __init__(self, concepts: Sequence[str]) -> None:
        self.ranks: dict[str, int] = {name: idx for idx, name in enumerate(concepts)}
        self.best: dict[date, tuple[int, ef.FactKey, ef._InstantPoint]] = {}
        self.pts: dict[date, ef._InstantPoint] = {}
        self.sorted_dates: list[date] = []

    def add(
        self,
        fact: ef.FinancialFact,
        key_tuple: ef.FactKey,
        first_filed: str,
        iso_cache: dict[str, date | None],
    ) -> bool:
        rank = self.ranks.get(fact.concept)
        if rank is None or fact.unit != "USD" or fact.start_date != "":
            return False
        else:
            pass
        e_dt = ef._parse_iso_cached(fact.end_date, iso_cache)
        if e_dt is None:
            return False
        else:
            pass
        cur = self.best.get(e_dt)
        if cur is None or rank < cur[0] or (rank == cur[0] and key_tuple == cur[1]):
            pt = ef._InstantPoint(
                end=e_dt,
                value=float(fact.value),
                filed=fact.filed,
                first_filed=first_filed,
                form=fact.form,
            )
            if cur is None:
                insort(self.sorted_dates, e_dt)
            else:
                pass
            self.best[e_dt] = (rank, key_tuple, pt)
            self.pts[e_dt] = pt
            return True
        else:
            return False


class _IncDurationGroup:
    """O(1)-per-fact incremental mirror of `edgar_facts._select_duration_series`."""

    __slots__ = (
        "ranks",
        "unit",
        "direct_only",
        "best",
        "by_year",
        "dirty_years",
        "quarters",
        "fy_only",
        "sorted_q",
        "sorted_fy",
    )

    def __init__(
        self,
        concepts: Sequence[str],
        unit: str = "USD",
        *,
        direct_only: bool = False,
    ) -> None:
        self.ranks: dict[str, int] = {name: idx for idx, name in enumerate(concepts)}
        self.unit = unit
        self.direct_only = direct_only
        self.best: dict[tuple[date, date], tuple[int, ef.FactKey, ef._DurationPoint]] = {}
        self.by_year: dict[int, dict[tuple[date, date], ef._DurationPoint]] = {}
        self.dirty_years: set[int] = set()
        self.quarters: dict[date, ef._DurationPoint] = {}
        self.fy_only: dict[date, ef._DurationPoint] = {}
        self.sorted_q: list[date] = []
        self.sorted_fy: list[date] = []

    def add(
        self,
        fact: ef.FinancialFact,
        key_tuple: ef.FactKey,
        first_filed: str,
        iso_cache: dict[str, date | None],
        dur_cache: dict[tuple[str, str], tuple[date, date] | None],
    ) -> tuple[date, date] | None:
        rank = self.ranks.get(fact.concept)
        if rank is None or fact.unit != self.unit or fact.start_date == "":
            return None
        else:
            pass
        d_key = (fact.start_date, fact.end_date)
        parsed = dur_cache.get(d_key)
        if parsed is None and d_key not in dur_cache:
            s_dt = ef._parse_iso_cached(fact.start_date, iso_cache)
            e_dt = ef._parse_iso_cached(fact.end_date, iso_cache)
            parsed = None if s_dt is None or e_dt is None or e_dt < s_dt else (s_dt, e_dt)
            dur_cache[d_key] = parsed
        else:
            pass
        if parsed is None:
            return None
        else:
            pass
        cur = self.best.get(parsed)
        if cur is None or rank < cur[0] or (rank == cur[0] and key_tuple == cur[1]):
            pt = ef._DurationPoint(
                start=parsed[0],
                end=parsed[1],
                value=float(fact.value),
                filed=fact.filed,
                first_filed=first_filed,
                form=fact.form,
                derived=False,
            )
            self.best[parsed] = (rank, key_tuple, pt)
            yr = parsed[0].year
            bucket = self.by_year.get(yr)
            if bucket is None:
                self.by_year[yr] = {parsed: pt}
            else:
                bucket[parsed] = pt
            self.dirty_years.add(yr)
            return parsed
        else:
            return None

    def flush(self) -> set[date]:
        """Recompute quarterly points ONLY for fiscal years touched by incoming facts."""
        if not self.dirty_years:
            return set()
        else:
            pass
        # Include adjacent year if start/end dates straddle year boundary within anchor tolerance.
        years_to_run: set[int] = set()
        for yr in self.dirty_years:
            years_to_run.add(yr - 1)
            years_to_run.add(yr)
            years_to_run.add(yr + 1)
        self.dirty_years.clear()

        sub_points: dict[tuple[date, date], ef._DurationPoint] = {}
        min_end: date | None = None
        max_end: date | None = None
        for yr in sorted(years_to_run):
            yb = self.by_year.get(yr)
            if not yb:
                continue
            else:
                pass
            for interval, pt in yb.items():
                sub_points[interval] = pt
                if min_end is None or pt.end < min_end:
                    min_end = pt.end
                else:
                    pass
                if max_end is None or pt.end > max_end:
                    max_end = pt.end
                else:
                    pass
        if not sub_points or min_end is None or max_end is None:
            return set()
        else:
            pass

        changed_dates: set[date] = set()
        if self.direct_only:
            new_q, new_fy = ef._build_direct_only_quarters(sub_points)
            for d_end, pt in new_q.items():
                if self.quarters.get(d_end) != pt:
                    if d_end not in self.quarters:
                        insort(self.sorted_q, d_end)
                    else:
                        pass
                    self.quarters[d_end] = pt
                    changed_dates.add(d_end)
                else:
                    pass
            for d_end, pt in new_fy.items():
                if self.fy_only.get(d_end) != pt:
                    if d_end not in self.fy_only:
                        insort(self.sorted_fy, d_end)
                    else:
                        pass
                    self.fy_only[d_end] = pt
                    changed_dates.add(d_end)
                else:
                    pass
        else:
            new_q, _ = ef._build_quarterly_flow(sub_points)
            for d_end, pt in new_q.items():
                if self.quarters.get(d_end) != pt:
                    if d_end not in self.quarters:
                        insort(self.sorted_q, d_end)
                    else:
                        pass
                    self.quarters[d_end] = pt
                    changed_dates.add(d_end)
                else:
                    pass
        return changed_dates


def _merge_canonical_dates_incremental(
    existing: list[date],
    new_dates: Sequence[date],
) -> list[date]:
    """Incrementally merge `new_dates` into canonical period-end dates."""
    if not new_dates:
        return existing
    else:
        pass
    # Only cluster around affected range; preserves exact `ef._canonical_dates` rule.
    if not existing:
        return ef._canonical_dates([new_dates])
    else:
        pass
    tol = ef.ANCHOR_TOLERANCE_DAYS
    added_any = False
    for d in sorted(new_dates):
        idx = bisect_left(existing, d)
        if idx < len(existing) and (existing[idx] - d).days <= tol:
            # If an earlier date arrives within cluster tolerance, full rebuild guarantees
            # exact match with `ef._canonical_dates` (earliest anchor wins).
            if d < existing[idx]:
                return ef._canonical_dates([existing, new_dates])
            else:
                continue
        elif idx > 0 and (d - existing[idx - 1]).days <= tol:
            continue
        else:
            existing.insert(idx, d)
            added_any = True
    if added_any:
        return existing
    else:
        return existing


def _latest_canonical_bs_date(
    groups: Sequence[_IncInstantGroup],
) -> date | None:
    """Compute exact `ef._canonical_dates([list(g.pts) ...])[-1]` in O(1) from group tails."""
    tail_dates: list[date] = []
    for g in groups:
        if g.sorted_dates:
            # Take last 2 dates per group so any 5-day tail cluster picks the earliest anchor.
            tail_dates.extend(g.sorted_dates[-2:])
        else:
            pass
    if not tail_dates:
        return None
    else:
        pass
    canon_tail = ef._canonical_dates([tail_dates])
    return canon_tail[-1] if canon_tail else None


def _compute_latest_bs_values(
    bs_dt: date,
    eq_g: _IncInstantGroup,
    cst_g: _IncInstantGroup,
    ca_g: _IncInstantGroup,
    sti_g: _IncInstantGroup,
    lt_nc_g: _IncInstantGroup,
    lt_tot_g: _IncInstantGroup,
    debt_cur_g: _IncInstantGroup,
    lt_cur_g: _IncInstantGroup,
    st_only_g: _IncInstantGroup,
    tot_debt_g: _IncInstantGroup,
) -> tuple[float | None, float | None, float | None]:
    """Exact mirror of `edgar_facts.facts_to_valuation_from_resolved` balance row calculation."""
    eq_pt = ef._nearest_instant(eq_g.pts, eq_g.sorted_dates, bs_dt)
    cst_pt = ef._nearest_instant(cst_g.pts, cst_g.sorted_dates, bs_dt)
    ca_pt = ef._nearest_instant(ca_g.pts, ca_g.sorted_dates, bs_dt)
    sti_pt = ef._nearest_instant(sti_g.pts, sti_g.sorted_dates, bs_dt)
    lt_nc_pt = ef._nearest_instant(lt_nc_g.pts, lt_nc_g.sorted_dates, bs_dt)
    lt_tot_pt = ef._nearest_instant(lt_tot_g.pts, lt_tot_g.sorted_dates, bs_dt)
    debt_cur_pt = ef._nearest_instant(debt_cur_g.pts, debt_cur_g.sorted_dates, bs_dt)
    lt_cur_pt = ef._nearest_instant(lt_cur_g.pts, lt_cur_g.sorted_dates, bs_dt)
    st_only_pt = ef._nearest_instant(st_only_g.pts, st_only_g.sorted_dates, bs_dt)
    tot_d_pt = ef._nearest_instant(tot_debt_g.pts, tot_debt_g.sorted_dates, bs_dt)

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

    total_debt_raw: float | None = None
    if lt_nc_pt is not None:
        total_debt_raw = lt_nc_pt.value + (
            current_debt_val if current_debt_val is not None else 0.0
        )
    elif lt_tot_pt is not None:
        total_debt_raw = lt_tot_pt.value + (
            st_only_pt.value if st_only_pt is not None and st_only_pt.value > 0 else 0.0
        )
    elif tot_d_pt is not None:
        total_debt_raw = tot_d_pt.value
    elif current_debt_val is not None:
        total_debt_raw = current_debt_val
    else:
        pass

    net_debt_raw: float | None = None
    if total_debt_raw is not None and cash_and_st is not None:
        net_debt_raw = total_debt_raw - cash_and_st
    else:
        pass

    td = _finite_num(total_debt_raw)
    total_debt = td if td is not None and td >= 0.0 else None
    net_debt = _finite_num(net_debt_raw)
    total_equity = _finite_num(eq_pt.value if eq_pt is not None else None)
    return total_debt, net_debt, total_equity


def _build_symbol_snapshots(
    facts: Sequence[ef.FinancialFact],
    *,
    submission: Mapping[str, object] | None,
    cal_start: str,
    cal_end: str,
    metrics: frozenset[SectorFundamentalMetric] = ALL_SECTOR_METRICS,
) -> list[_SymbolFilingSnapshot]:
    """Build chronological PIT filing snapshots via a single-pass O(F) incremental sweep."""
    needed_concepts = concepts_for_metrics(metrics)
    relevant = [
        f
        for f in facts
        if f.form in ef.SEC_FORMS
        and f.concept in needed_concepts
        and math.isfinite(f.value)
        and f.filed
    ]
    if not relevant:
        return []
    else:
        pass

    need_pe = "pe" in metrics
    need_de = "debt_equity" in metrics
    need_nde = "net_debt_ebitda" in metrics
    need_gm = "gross_margin" in metrics
    need_income = need_pe or need_nde or need_gm
    need_balance = need_de or need_nde

    # Infer verified split ratios strictly from ASC 260 restatements (undoing retroactive split
    # adjustment already present in `daily_bars.close`; zero financial values leak across dates).
    if need_income:
        basis = sb.infer_share_basis(relevant, latest_bar_date=cal_end)
    else:
        basis = sb.ShareBasisReport(
            status="no_edgar_facts",
            events=(),
            last_share_filed=None,
            conflict_notes=(),
        )

    facts_le_end = [f for f in relevant if f.filed <= cal_end]
    if not facts_le_end:
        return []
    else:
        pass

    facts_le_end.sort(key=lambda f: (f.filed, f.accn))
    all_filing_dates = sorted({f.filed for f in facts_le_end})

    # Keep only the latest filing date on/before `cal_start` plus all subsequent filing dates.
    start_pos = bisect_right(all_filing_dates, cal_start) - 1
    eval_dates = all_filing_dates[start_pos:] if start_pos > 0 else all_filing_dates

    snaps: list[_SymbolFilingSnapshot] = []
    resolved: dict[ef.FactKey, ef.FinancialFact] = {}
    first_filed: dict[ef.FactKey, str] = {}
    by_cu: ef.ConceptUnitMap = {}
    iso_cache: dict[str, date | None] = {}
    dur_cache: dict[tuple[str, str], tuple[date, date] | None] = {}

    # Incremental balance-sheet instant groups (O(1) per fact).
    eq_g = _IncInstantGroup(ef.EQUITY_CONCEPTS)
    cst_g = _IncInstantGroup(ef.CASH_AND_ST_CONCEPTS)
    ca_g = _IncInstantGroup(ef.CASH_CONCEPTS)
    sti_g = _IncInstantGroup(ef.ST_INVESTMENTS_CONCEPTS)
    lt_nc_g = _IncInstantGroup(ef.LT_DEBT_NONCURRENT_CONCEPTS)
    lt_tot_g = _IncInstantGroup(ef.LT_DEBT_TOTAL_CONCEPTS)
    debt_cur_g = _IncInstantGroup(ef.DEBT_CURRENT_CONCEPTS)
    lt_cur_g = _IncInstantGroup(ef.LT_DEBT_CURRENT_CONCEPTS)
    st_only_g = _IncInstantGroup(ef.ST_ONLY_DEBT_CONCEPTS)
    tot_debt_g = _IncInstantGroup(ef.TOTAL_DEBT_FALLBACK_CONCEPTS)
    bs_anchor_groups = (eq_g, cst_g, ca_g, lt_nc_g, lt_tot_g)
    all_bs_groups = (
        eq_g,
        cst_g,
        ca_g,
        sti_g,
        lt_nc_g,
        lt_tot_g,
        debt_cur_g,
        lt_cur_g,
        st_only_g,
        tot_debt_g,
    )
    bs_by_concept: dict[str, list[_IncInstantGroup]] = {}
    for g in all_bs_groups:
        for cname in g.ranks:
            bs_by_concept.setdefault(cname, []).append(g)

    # Incremental income duration groups (O(1) per fact, flush touched fiscal years only).
    rev_std_g = _IncDurationGroup(ef.REVENUE_CONCEPTS, "USD")
    rev_fin_g = _IncDurationGroup(ef.FINANCIAL_REVENUE_CONCEPTS, "USD")
    rev_last_g = _IncDurationGroup(ef.REVENUE_LAST_RESORT_CONCEPTS, "USD")
    comp_pair_groups = tuple(
        (_IncDurationGroup((c1,), "USD"), _IncDurationGroup((c2,), "USD"))
        for c1, c2 in ef.REVENUE_COMPOSITE_PAIRS
    )
    cost_g = _IncDurationGroup(ef.COST_OF_REVENUE_CONCEPTS, "USD")
    gp_g = _IncDurationGroup(ef.GROSS_PROFIT_CONCEPTS, "USD")
    ni_g = _IncDurationGroup(ef.NET_INCOME_CONCEPTS, "USD")
    opinc_g = _IncDurationGroup(ef.OPERATING_INCOME_CONCEPTS, "USD")
    da_g = _IncDurationGroup(ef.DA_CONCEPTS, "USD")
    shares_g = _IncDurationGroup(ef.DILUTED_SHARES_CONCEPTS, "shares", direct_only=True)
    eps_g = _IncDurationGroup(ef.DILUTED_EPS_CONCEPTS, "USD/shares", direct_only=True)

    # Merged revenue duration points bucketed by fiscal year for O(1) incremental revenue flow.
    rev_merged_by_year: dict[int, dict[tuple[date, date], ef._DurationPoint]] = {}
    rev_dirty_years: set[int] = set()
    rev_quarters: dict[date, ef._DurationPoint] = {}
    rev_sorted_q: list[date] = []
    was_financial_filer = ef._is_financial_filer(by_cu, submission)

    # Map concept -> which duration groups listen to it.
    rev_component_concepts: set[str] = set(ef.REVENUE_CONCEPTS)
    rev_component_concepts.update(ef.FINANCIAL_REVENUE_CONCEPTS)
    rev_component_concepts.update(ef.REVENUE_LAST_RESORT_CONCEPTS)
    for c1, c2 in ef.REVENUE_COMPOSITE_PAIRS:
        rev_component_concepts.add(c1)
        rev_component_concepts.add(c2)

    # Incremental income row cache & cover-page shares state.
    income_dates: list[date] = []
    inc_rows_by_date: dict[date, dict[str, object]] = {}
    cached_jump_cutoff: str | None = None
    shares_factor_cache: dict[str, float] = {}
    cover_candidates: list[tuple[date, str, str, float]] = []
    cover_dirty = False
    cached_bs_tuple: tuple[date | None, float | None, float | None, float | None] = (
        None,
        None,
        None,
        None,
    )

    def _rebuild_revenue_for_years(years: set[int], is_fin: bool) -> set[date]:
        if not years:
            return set()
        else:
            pass
        run_yrs: set[int] = set()
        for yr in years:
            run_yrs.add(yr - 1)
            run_yrs.add(yr)
            run_yrs.add(yr + 1)
        sub_pts: dict[tuple[date, date], ef._DurationPoint] = {}
        for yr in sorted(run_yrs):
            # Re-merge revenue sources for this fiscal year in exact `edgar_facts` priority order.
            yr_map: dict[tuple[date, date], ef._DurationPoint] = {}
            # Build composite pairs for `yr`.
            yr_comp: dict[tuple[date, date], ef._DurationPoint] = {}
            for g1, g2 in comp_pair_groups:
                b1 = g1.by_year.get(yr)
                b2 = g2.by_year.get(yr)
                if not b1 or not b2:
                    continue
                else:
                    pass
                for interval, pt1 in b1.items():
                    if interval in yr_comp or interval not in b2:
                        continue
                    else:
                        pass
                    pt2 = b2[interval]
                    yr_comp[interval] = ef._DurationPoint(
                        start=pt1.start,
                        end=pt1.end,
                        value=pt1.value + pt2.value,
                        filed=max(pt1.filed, pt2.filed),
                        first_filed=max(pt1.first_filed, pt2.first_filed),
                        form=pt1.form if pt1.filed >= pt2.filed else pt2.form,
                        derived=True,
                    )
            yr_std = rev_std_g.by_year.get(yr) or {}
            yr_fin = rev_fin_g.by_year.get(yr) or {}
            yr_last = rev_last_g.by_year.get(yr) or {}
            order = (yr_fin, yr_comp, yr_last, yr_std) if is_fin else (yr_std, yr_comp, yr_last)
            for src in order:
                for interval, pt in src.items():
                    if interval not in yr_map:
                        yr_map[interval] = pt
                    else:
                        pass
            if yr_map:
                rev_merged_by_year[yr] = yr_map
                sub_pts.update(yr_map)
            else:
                rev_merged_by_year.pop(yr, None)
        if not sub_pts:
            return set()
        else:
            pass
        new_q, _ = ef._build_quarterly_flow(sub_pts)
        changed: set[date] = set()
        for d_end, pt in new_q.items():
            if rev_quarters.get(d_end) != pt:
                if d_end not in rev_quarters:
                    insort(rev_sorted_q, d_end)
                else:
                    pass
                rev_quarters[d_end] = pt
                changed.add(d_end)
            else:
                pass
        return changed

    fact_idx = 0
    total_facts = len(facts_le_end)

    for fd in eval_dates:
        batch_start = fact_idx
        while fact_idx < total_facts and facts_le_end[fact_idx].filed <= fd:
            fact_idx += 1
        batch = facts_le_end[batch_start:fact_idx]
        bs_dirty = False
        inc_dirty = False
        shares_dirty = False

        if batch:
            ef.apply_facts_to_resolved(batch, resolved, first_filed, by_cu)
            for fact in batch:
                cname = fact.concept
                key_t: ef.FactKey = (
                    fact.taxonomy,
                    cname,
                    fact.start_date,
                    fact.end_date,
                    fact.unit,
                )
                ff = first_filed.get(key_t, fact.filed)

                if cname == COVER_PAGE_SHARES_CONCEPT:
                    if (
                        need_pe
                        and not sb.is_filing_blocked_by_conflict(fact.filed, basis)
                        and fact.unit == "shares"
                    ):
                        val_pos = _finite_pos(fact.value)
                        end_dt = ef._parse_iso_cached(fact.end_date, iso_cache)
                        if val_pos is not None and end_dt is not None:
                            cover_candidates.append((end_dt, fact.filed, fact.accn, val_pos))
                            cover_dirty = True
                        else:
                            pass
                    else:
                        pass
                    continue
                else:
                    pass

                if need_balance and cname in bs_by_concept:
                    for grp in bs_by_concept[cname]:
                        if grp.add(fact, key_t, ff, iso_cache):
                            bs_dirty = True
                        else:
                            pass
                else:
                    pass

                if need_income:
                    if cname in rev_component_concepts:
                        hit_rev: tuple[date, date] | None = None
                        for rgrp in (rev_std_g, rev_fin_g, rev_last_g):
                            if cname in rgrp.ranks:
                                h = rgrp.add(fact, key_t, ff, iso_cache, dur_cache)
                                if h is not None:
                                    hit_rev = h
                                else:
                                    pass
                            else:
                                pass
                        for g1, g2 in comp_pair_groups:
                            if cname in g1.ranks:
                                h = g1.add(fact, key_t, ff, iso_cache, dur_cache)
                                if h is not None:
                                    hit_rev = h
                                else:
                                    pass
                            else:
                                pass
                            if cname in g2.ranks:
                                h = g2.add(fact, key_t, ff, iso_cache, dur_cache)
                                if h is not None:
                                    hit_rev = h
                                else:
                                    pass
                            else:
                                pass
                        if hit_rev is not None:
                            rev_dirty_years.add(hit_rev[0].year)
                            inc_dirty = True
                        else:
                            pass
                    else:
                        pass
                    if need_gm and cname in cost_g.ranks:
                        if cost_g.add(fact, key_t, ff, iso_cache, dur_cache) is not None:
                            inc_dirty = True
                        else:
                            pass
                    else:
                        pass
                    if need_gm and cname in gp_g.ranks:
                        if gp_g.add(fact, key_t, ff, iso_cache, dur_cache) is not None:
                            inc_dirty = True
                        else:
                            pass
                    else:
                        pass
                    if cname in ni_g.ranks:
                        if ni_g.add(fact, key_t, ff, iso_cache, dur_cache) is not None:
                            inc_dirty = True
                        else:
                            pass
                    else:
                        pass
                    if need_nde and cname in opinc_g.ranks:
                        if opinc_g.add(fact, key_t, ff, iso_cache, dur_cache) is not None:
                            inc_dirty = True
                        else:
                            pass
                    else:
                        pass
                    if need_nde and cname in da_g.ranks:
                        if da_g.add(fact, key_t, ff, iso_cache, dur_cache) is not None:
                            inc_dirty = True
                        else:
                            pass
                    else:
                        pass
                    if cname in shares_g.ranks:
                        if shares_g.add(fact, key_t, ff, iso_cache, dur_cache) is not None:
                            inc_dirty = True
                            shares_dirty = True
                        else:
                            pass
                    else:
                        pass
                    if cname in eps_g.ranks:
                        if eps_g.add(fact, key_t, ff, iso_cache, dur_cache) is not None:
                            inc_dirty = True
                        else:
                            pass
                    else:
                        pass
                else:
                    pass
        else:
            pass

        fd_dt = ef._parse_iso_cached(fd, iso_cache)
        if fd_dt is None:
            continue
        else:
            pass

        if need_income:
            is_fin_now = ef._is_financial_filer(by_cu, submission)
            if is_fin_now != was_financial_filer:
                was_financial_filer = is_fin_now
                rev_dirty_years.update(rev_std_g.by_year.keys())
                rev_dirty_years.update(rev_fin_g.by_year.keys())
                rev_dirty_years.update(rev_last_g.by_year.keys())
                for g1, _ in comp_pair_groups:
                    rev_dirty_years.update(g1.by_year.keys())
                rev_quarters.clear()
                rev_sorted_q.clear()
                inc_dirty = True
            else:
                pass

            if inc_dirty:
                ch_rev = _rebuild_revenue_for_years(rev_dirty_years, is_fin_now)
                rev_dirty_years.clear()
                ch_cost = cost_g.flush() if need_gm else set()
                ch_gp = gp_g.flush() if need_gm else set()
                ch_ni = ni_g.flush()
                ch_op = opinc_g.flush() if need_nde else set()
                ch_da = da_g.flush() if need_nde else set()
                ch_sh = shares_g.flush()
                ch_eps = eps_g.flush()

                anchor_new = list(ch_rev | ch_ni | ch_eps)
                if anchor_new:
                    old_len = len(income_dates)
                    income_dates = _merge_canonical_dates_incremental(income_dates, anchor_new)
                    if len(income_dates) != old_len:
                        shares_dirty = True
                    else:
                        pass
                else:
                    pass

                # Rebuild only income rows whose dates are within anchor tolerance of changed dates.
                all_changed = ch_rev | ch_cost | ch_gp | ch_ni | ch_op | ch_da | ch_sh | ch_eps
                if all_changed and income_dates:
                    min_ch = min(all_changed) - timedelta(days=ef.ANCHOR_TOLERANCE_DAYS)
                    max_ch = max(all_changed) + timedelta(days=ef.ANCHOR_TOLERANCE_DAYS)
                    lo_i = bisect_left(income_dates, min_ch)
                    hi_i = bisect_right(income_dates, max_ch)
                    for d in income_dates[lo_i:hi_i]:
                        r_pt = ef._nearest_point(rev_quarters, rev_sorted_q, d)
                        c_pt = (
                            ef._nearest_point(cost_g.quarters, cost_g.sorted_q, d)
                            if need_gm
                            else None
                        )
                        g_pt = (
                            ef._nearest_point(gp_g.quarters, gp_g.sorted_q, d) if need_gm else None
                        )
                        op_pt = (
                            ef._nearest_point(opinc_g.quarters, opinc_g.sorted_q, d)
                            if need_nde
                            else None
                        )
                        da_pt = (
                            ef._nearest_point(da_g.quarters, da_g.sorted_q, d) if need_nde else None
                        )
                        n_pt = ef._nearest_point(ni_g.quarters, ni_g.sorted_q, d)
                        sh_pt = ef._nearest_point(
                            shares_g.quarters, shares_g.sorted_q, d
                        ) or ef._nearest_point(shares_g.fy_only, shares_g.sorted_fy, d)
                        e_pt = ef._nearest_point(eps_g.quarters, eps_g.sorted_q, d)

                        if not any((r_pt, c_pt, g_pt, op_pt, da_pt, n_pt, sh_pt, e_pt)):
                            inc_rows_by_date.pop(d, None)
                            continue
                        else:
                            pass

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

                        shares_filed = sh_pt.filed if sh_pt is not None else None
                        if shares_filed is not None:
                            shares_factor = shares_factor_cache.get(shares_filed)
                            if shares_factor is None:
                                shares_factor = sb.factor_for_filing(shares_filed, basis.events)
                                shares_factor_cache[shares_filed] = shares_factor
                            else:
                                pass
                        else:
                            shares_factor = 1.0

                        inc_rows_by_date[d] = {
                            "date": d.isoformat(),
                            "revenue": r_pt.value if r_pt is not None else None,
                            "grossProfit": gross_profit,
                            "ebitda": ebitda,
                            "netIncome": n_pt.value if n_pt is not None else None,
                            "weightedAverageShsOutDil": sh_pt.value if sh_pt is not None else None,
                            "sharesFiled": shares_filed,
                            "sharesBasisFactor": shares_factor,
                        }
                else:
                    pass
            else:
                pass
        else:
            pass

        if need_balance and bs_dirty:
            bs_dt = _latest_canonical_bs_date(bs_anchor_groups)
            if bs_dt is not None:
                td_v, nd_v, eq_v = _compute_latest_bs_values(
                    bs_dt,
                    eq_g,
                    cst_g,
                    ca_g,
                    sti_g,
                    lt_nc_g,
                    lt_tot_g,
                    debt_cur_g,
                    lt_cur_g,
                    st_only_g,
                    tot_debt_g,
                )
                cached_bs_tuple = (bs_dt, td_v, nd_v, eq_v)
            else:
                cached_bs_tuple = (None, None, None, None)
        else:
            pass

        # Extract last 4 income rows in O(1) for TTM calculations.
        tail_inc: list[dict[str, object]] = []
        for d in income_dates[-4:]:
            row = inc_rows_by_date.get(d)
            if row is not None:
                tail_inc.append(row)
            else:
                pass

        rev_pair = _ttm_4q_sum(tail_inc, "revenue") if need_gm else None
        gp_pair = _ttm_4q_sum(tail_inc, "grossProfit") if need_gm else None
        ni_pair = _ttm_4q_sum(tail_inc, "netIncome") if need_pe else None
        ebitda_pair = _ttm_4q_sum(tail_inc, "ebitda") if need_nde else None

        inc_end: date | None = None
        for pair in (ni_pair, rev_pair, gp_pair, ebitda_pair):
            if pair is not None:
                inc_end = pair[1]
                break
            else:
                pass

        adj_shares: float | None = None
        shares_end: date | None = None
        if need_pe and basis.status != "conflict":
            cover = _cover_page_shares_from_candidates(cover_candidates, fd_dt, basis)
            if shares_dirty:
                if basis.conflict_cutoff_filed is not None:
                    jump_inc_q = [
                        inc_rows_by_date[d]
                        for d in income_dates
                        if d in inc_rows_by_date
                        and not sb.is_filing_blocked_by_conflict(
                            str(inc_rows_by_date[d].get("sharesFiled") or "") or None, basis
                        )
                    ]
                else:
                    jump_inc_q = [
                        inc_rows_by_date[d] for d in income_dates if d in inc_rows_by_date
                    ]
                cached_jump_cutoff, _ = sb.find_unexplained_step_jump_cutoff(jump_inc_q)
            else:
                pass
            jump_cutoff = cached_jump_cutoff
            if (
                cover is not None
                and jump_cutoff is not None
                and cover[1].isoformat() <= jump_cutoff
            ):
                cover = None
            else:
                pass
            q_sh: float | None = None
            q_end: date | None = None
            if tail_inc:
                latest_inc = tail_inc[-1]
                inc_day_str = str(latest_inc.get("date") or "")[:10]
                parsed_inc_dt = ef._parse_iso_cached(inc_day_str, iso_cache)
                inc_shares_filed = str(latest_inc.get("sharesFiled") or "") or None
                if (
                    parsed_inc_dt is not None
                    and parsed_inc_dt <= fd_dt
                    and not sb.is_filing_blocked_by_conflict(inc_shares_filed, basis)
                    and (jump_cutoff is None or inc_day_str > jump_cutoff)
                ):
                    eff = sb.effective_shares(latest_inc)
                    if eff is not None:
                        q_sh = eff
                        q_end = parsed_inc_dt
                    else:
                        pass
                else:
                    pass
            else:
                pass

            if cover is not None and (q_end is None or cover[1] >= q_end):
                adj_shares, shares_end = cover
            elif q_sh is not None and q_end is not None:
                adj_shares, shares_end = q_sh, q_end
            else:
                pass
            _ = cover_dirty
        else:
            pass

        bs_end: date | None = None
        total_debt: float | None = None
        net_debt: float | None = None
        total_equity: float | None = None
        c_bs_dt, c_td, c_nd, c_eq = cached_bs_tuple
        if c_bs_dt is not None and c_bs_dt <= fd_dt:
            bs_end = c_bs_dt
            total_debt = c_td
            net_debt = c_nd
            total_equity = c_eq
        else:
            pass

        snaps.append(
            _SymbolFilingSnapshot(
                filed=fd,
                inc_period_end=inc_end,
                ttm_revenue=rev_pair[0] if rev_pair is not None else None,
                ttm_gross_profit=gp_pair[0] if gp_pair is not None else None,
                ttm_net_income=ni_pair[0] if ni_pair is not None else None,
                ttm_ebitda=ebitda_pair[0] if ebitda_pair is not None else None,
                shares_period_end=shares_end,
                adj_shares=adj_shares,
                bs_period_end=bs_end,
                total_debt=total_debt,
                net_debt=net_debt,
                total_equity=total_equity,
                inc_ord=inc_end.toordinal() if inc_end is not None else -(10**9),
                shares_ord=shares_end.toordinal() if shares_end is not None else -(10**9),
                bs_ord=bs_end.toordinal() if bs_end is not None else -(10**9),
            )
        )

    return snaps


def _clean_bars_le(
    bars: Sequence[Bar],
    cal_end: str,
    ord_cache: dict[str, int | None],
) -> list[tuple[str, int, float]]:
    dedup: dict[str, float] = {}
    isfinite = math.isfinite
    for b in bars:
        c = b.close
        if b.date <= cal_end and isfinite(c) and c > 0.0:
            dedup[b.date] = c
        else:
            pass
    out: list[tuple[str, int, float]] = []
    for d in sorted(dedup):
        o = ord_cache.get(d)
        if o is None and d not in ord_cache:
            dt = _parse_day(d)
            o = dt.toordinal() if dt is not None else None
            ord_cache[d] = o
        else:
            pass
        if o is not None:
            out.append((d, o, dedup[d]))
        else:
            pass
    return out


def compute_sector_fundamental_series(
    *,
    calendar: Sequence[str],
    constituents: Sequence[str],
    bars_by_symbol: Mapping[str, Sequence[Bar]],
    facts_by_symbol: Mapping[str, Sequence[ef.FinancialFact]],
    submissions_by_symbol: Mapping[str, Mapping[str, object] | None] | None = None,
    metrics: frozenset[SectorFundamentalMetric],
    min_coverage: float = MIN_COVERAGE_RATIO,
    as_of: str | None = None,
) -> dict[SectorFundamentalMetric, Series]:
    """Compute strictly point-in-time aggregate sector/industry fundamental series over `calendar`.

    Only dates where `eligible_constituents >= ceil(min_coverage * len(constituents))` and the
    aggregate denominator is strictly positive are emitted.
    """
    if min_coverage <= 0.0 or min_coverage > 1.0:
        raise ValueError("min_coverage must lie in (0, 1]")
    else:
        pass
    out: dict[SectorFundamentalMetric, Series] = {m: [] for m in metrics}
    unique_syms = list(dict.fromkeys(s.strip().upper() for s in constituents if s.strip()))
    cal = sorted({d[:10] for d in calendar if d and (as_of is None or d[:10] <= as_of)})
    if not unique_syms or not cal or not metrics:
        return out
    else:
        pass

    cal_start = cal[0]
    cal_end = cal[-1]
    subs = submissions_by_symbol or {}
    need_pe = "pe" in metrics
    need_de = "debt_equity" in metrics
    need_nde = "net_debt_ebitda" in metrics
    need_gm = "gross_margin" in metrics
    min_count = math.ceil(min_coverage * len(unique_syms))
    ord_cache: dict[str, int | None] = {}

    snaps_by_sym: dict[str, list[_SymbolFilingSnapshot]] = {}
    bars_clean: dict[str, list[tuple[str, int, float]]] = {}
    for sym in unique_syms:
        sym_facts = facts_by_symbol.get(sym, ())
        if sym_facts:
            snaps = _build_symbol_snapshots(
                sym_facts,
                submission=subs.get(sym),
                cal_start=cal_start,
                cal_end=cal_end,
                metrics=metrics,
            )
            if snaps:
                snaps_by_sym[sym] = snaps
            else:
                pass
        else:
            pass
        if need_pe:
            bars_clean[sym] = _clean_bars_le(bars_by_symbol.get(sym, ()), cal_end, ord_cache)
        else:
            pass

    if len(snaps_by_sym) < min_count:
        return out
    else:
        pass

    active_syms = sorted(snaps_by_sym)
    earliest_filing = min(snaps_by_sym[sym][0].filed for sym in active_syms)
    sym_snaps = [snaps_by_sym[sym] for sym in active_syms]
    sym_bars = [bars_clean.get(sym, []) for sym in active_syms]
    n_active = len(active_syms)
    snap_ptrs = [-1] * n_active
    bar_ptrs = [-1] * n_active
    stale_lim = MAX_STATEMENT_STALE_DAYS
    bar_lag_lim = MAX_BAR_LAG_DAYS
    isfinite = math.isfinite

    for day in cal:
        if day < earliest_filing:
            continue
        else:
            pass
        day_ord = ord_cache.get(day)
        if day_ord is None and day not in ord_cache:
            day_dt = _parse_day(day)
            day_ord = day_dt.toordinal() if day_dt is not None else None
            ord_cache[day] = day_ord
        else:
            pass
        if day_ord is None:
            continue
        else:
            pass

        sum_mcap = 0.0
        sum_ni = 0.0
        cnt_pe = 0

        sum_debt = 0.0
        sum_eq = 0.0
        cnt_de = 0

        sum_nd = 0.0
        sum_ebitda = 0.0
        cnt_nde = 0

        sum_gp = 0.0
        sum_rev = 0.0
        cnt_gm = 0

        inc_cut = day_ord - stale_lim
        bar_cut = day_ord - bar_lag_lim

        for i in range(n_active):
            snaps = sym_snaps[i]
            sp = snap_ptrs[i]
            n_snaps = len(snaps)
            while sp + 1 < n_snaps and snaps[sp + 1].filed <= day:
                sp += 1
            snap_ptrs[i] = sp
            if sp < 0:
                continue
            else:
                pass
            snap = snaps[sp]

            inc_fresh = snap.inc_ord >= inc_cut
            bs_fresh = snap.bs_ord >= inc_cut

            if need_pe and inc_fresh and snap.ttm_net_income is not None:
                if snap.adj_shares is not None and snap.shares_ord >= inc_cut:
                    sbars = sym_bars[i]
                    bp = bar_ptrs[i]
                    n_bars = len(sbars)
                    while bp + 1 < n_bars and sbars[bp + 1][0] <= day:
                        bp += 1
                    bar_ptrs[i] = bp
                    if bp >= 0 and sbars[bp][1] >= bar_cut:
                        mcap = sbars[bp][2] * snap.adj_shares
                        if isfinite(mcap) and mcap > 0.0:
                            sum_mcap += mcap
                            sum_ni += snap.ttm_net_income
                            cnt_pe += 1
                        else:
                            pass
                    else:
                        pass
                else:
                    pass
            else:
                pass

            if (
                need_de
                and bs_fresh
                and snap.total_debt is not None
                and snap.total_equity is not None
            ):
                sum_debt += snap.total_debt
                sum_eq += snap.total_equity
                cnt_de += 1
            else:
                pass

            if (
                need_nde
                and bs_fresh
                and inc_fresh
                and snap.net_debt is not None
                and snap.ttm_ebitda is not None
            ):
                sum_nd += snap.net_debt
                sum_ebitda += snap.ttm_ebitda
                cnt_nde += 1
            else:
                pass

            if (
                need_gm
                and inc_fresh
                and snap.ttm_gross_profit is not None
                and snap.ttm_revenue is not None
                and snap.ttm_revenue > 0.0
            ):
                sum_gp += snap.ttm_gross_profit
                sum_rev += snap.ttm_revenue
                cnt_gm += 1
            else:
                pass

        if need_pe and cnt_pe >= min_count and sum_ni > 0.0:
            pe_val = sum_mcap / sum_ni
            if math.isfinite(pe_val) and pe_val > 0.0:
                out["pe"].append((day, round(pe_val, 4)))
            else:
                pass
        else:
            pass

        if need_de and cnt_de >= min_count and sum_eq > 0.0:
            de_val = sum_debt / sum_eq
            if math.isfinite(de_val):
                out["debt_equity"].append((day, round(de_val, 4)))
            else:
                pass
        else:
            pass

        if need_nde and cnt_nde >= min_count and sum_ebitda > 0.0:
            nde_val = sum_nd / sum_ebitda
            if math.isfinite(nde_val):
                out["net_debt_ebitda"].append((day, round(nde_val, 4)))
            else:
                pass
        else:
            pass

        if need_gm and cnt_gm >= min_count and sum_rev > 0.0:
            gm_val = (sum_gp / sum_rev) * 100.0
            if math.isfinite(gm_val):
                out["gross_margin"].append((day, round(gm_val, 4)))
            else:
                pass
        else:
            pass

    return out
