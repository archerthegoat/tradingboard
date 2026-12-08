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
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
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


def _cover_page_shares_at_filing(
    facts_le: Sequence[ef.FinancialFact],
    filed_dt: date,
    basis: sb.ShareBasisReport,
) -> tuple[float, date] | None:
    """Latest non-ambiguous cover-page share count strictly known by `filed_dt`."""
    candidates: list[tuple[date, str, str, float]] = []
    for fact in facts_le:
        if (
            fact.concept != COVER_PAGE_SHARES_CONCEPT
            or fact.unit != "shares"
            or fact.form not in ef.SEC_FORMS
        ):
            continue
        else:
            pass
        val_pos = _finite_pos(fact.value)
        end_dt = _parse_day(fact.end_date)
        if val_pos is None or end_dt is None or sb.is_filing_blocked_by_conflict(fact.filed, basis):
            continue
        else:
            pass
        candidates.append((end_dt, fact.filed, fact.accn, val_pos))
    return _cover_page_shares_from_candidates(candidates, filed_dt, basis)


def _build_symbol_snapshots(
    facts: Sequence[ef.FinancialFact],
    *,
    submission: Mapping[str, object] | None,
    cal_start: str,
    cal_end: str,
    metrics: frozenset[SectorFundamentalMetric] = ALL_SECTOR_METRICS,
) -> list[_SymbolFilingSnapshot]:
    """Build chronological point-in-time filing snapshots for one symbol up to `cal_end`."""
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
    cover_candidates: list[tuple[date, str, str, float]] = []
    cached_inc_q: Sequence[Mapping[str, object]] = ()
    cached_bs_q: Sequence[Mapping[str, object]] = ()
    fact_idx = 0
    total_facts = len(facts_le_end)

    for fd in eval_dates:
        batch_start = fact_idx
        while fact_idx < total_facts and facts_le_end[fact_idx].filed <= fd:
            fact_idx += 1
        batch = facts_le_end[batch_start:fact_idx]
        batch_touches_income = False
        batch_touches_balance = False
        if batch:
            ef.apply_facts_to_resolved(batch, resolved, first_filed, by_cu)
            for fact in batch:
                if fact.concept in _BALANCE_DEBT_EQUITY_CONCEPTS:
                    batch_touches_balance = True
                elif fact.concept == COVER_PAGE_SHARES_CONCEPT:
                    if (
                        need_pe
                        and not sb.is_filing_blocked_by_conflict(fact.filed, basis)
                        and fact.unit == "shares"
                    ):
                        val_pos = _finite_pos(fact.value)
                        end_dt = ef._parse_iso_cached(fact.end_date, iso_cache)
                        if val_pos is not None and end_dt is not None:
                            cover_candidates.append((end_dt, fact.filed, fact.accn, val_pos))
                        else:
                            pass
                    else:
                        pass
                else:
                    batch_touches_income = True
        else:
            pass

        fd_dt = ef._parse_iso_cached(fd, iso_cache)
        if fd_dt is None:
            continue
        else:
            pass

        recompute_income = need_income and (batch_touches_income or not cached_inc_q)
        recompute_balance = need_balance and (batch_touches_balance or not cached_bs_q)
        if recompute_income or recompute_balance:
            bundle = ef.facts_to_valuation_from_resolved(
                resolved,
                first_filed,
                by_cu,
                basis=basis,
                submission=submission,
                include_income=recompute_income,
                include_cashflow=False,
                include_balance=recompute_balance,
                include_op_da=need_nde,
                latest_balance_only=True,
                iso_cache=iso_cache,
                dur_cache=dur_cache,
            )
            if recompute_income:
                cached_inc_q = bundle.fundamentals.get("income_quarter") or ()
            else:
                pass
            if recompute_balance:
                cached_bs_q = bundle.fundamentals.get("balance_quarter") or ()
            else:
                pass
        else:
            pass
        inc_q = cached_inc_q
        bs_q = cached_bs_q

        rev_pair = _ttm_4q_sum(inc_q, "revenue") if need_gm else None
        gp_pair = _ttm_4q_sum(inc_q, "grossProfit") if need_gm else None
        ni_pair = _ttm_4q_sum(inc_q, "netIncome") if need_pe else None
        ebitda_pair = _ttm_4q_sum(inc_q, "ebitda") if need_nde else None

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
            if basis.conflict_cutoff_filed is not None:
                jump_inc_q = [
                    r
                    for r in inc_q
                    if not sb.is_filing_blocked_by_conflict(
                        str(r.get("sharesFiled") or "") or None, basis
                    )
                ]
            else:
                jump_inc_q = inc_q
            jump_cutoff, _ = sb.find_unexplained_step_jump_cutoff(jump_inc_q)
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
            if inc_q:
                latest_inc = inc_q[-1]
                inc_day_str = str(latest_inc.get("date") or "")[:10]
                parsed_inc_dt = _parse_day(inc_day_str)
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
        else:
            pass

        bs_end: date | None = None
        total_debt: float | None = None
        net_debt: float | None = None
        total_equity: float | None = None
        if bs_q:
            latest_bs = bs_q[-1]
            parsed_bs_dt = _parse_day(latest_bs.get("date"))
            if parsed_bs_dt is not None and parsed_bs_dt <= fd_dt:
                bs_end = parsed_bs_dt
                td = _finite_num(latest_bs.get("totalDebt"))
                total_debt = td if td is not None and td >= 0.0 else None
                net_debt = _finite_num(latest_bs.get("netDebt"))
                total_equity = _finite_num(latest_bs.get("totalStockholdersEquity"))
            else:
                pass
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
            )
        )

    return snaps


def _clean_bars_le(bars: Sequence[Bar], cal_end: str) -> list[tuple[str, date, float]]:
    dedup: dict[str, float] = {}
    for b in bars:
        if b.date <= cal_end and math.isfinite(b.close) and b.close > 0.0:
            dedup[b.date] = b.close
        else:
            pass
    out: list[tuple[str, date, float]] = []
    for d in sorted(dedup):
        dt = _parse_day(d)
        if dt is not None:
            out.append((d, dt, dedup[d]))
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

    snaps_by_sym: dict[str, list[_SymbolFilingSnapshot]] = {}
    bars_clean: dict[str, list[tuple[str, date, float]]] = {}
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
            bars_clean[sym] = _clean_bars_le(bars_by_symbol.get(sym, ()), cal_end)
        else:
            pass

    if len(snaps_by_sym) < min_count:
        return out
    else:
        pass

    active_syms = sorted(snaps_by_sym)
    earliest_filing = min(snaps_by_sym[sym][0].filed for sym in active_syms)
    snap_ptr: dict[str, int] = {sym: -1 for sym in active_syms}
    bar_ptr: dict[str, int] = {sym: -1 for sym in active_syms}

    for day in cal:
        if day < earliest_filing:
            continue
        else:
            pass
        day_dt = _parse_day(day)
        if day_dt is None:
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

        for sym in active_syms:
            snaps = snaps_by_sym[sym]
            sp = snap_ptr[sym]
            n_snaps = len(snaps)
            while sp + 1 < n_snaps and snaps[sp + 1].filed <= day:
                sp += 1
            snap_ptr[sym] = sp
            if sp < 0:
                continue
            else:
                pass
            snap = snaps[sp]

            inc_fresh = (
                snap.inc_period_end is not None
                and (day_dt - snap.inc_period_end).days <= MAX_STATEMENT_STALE_DAYS
            )
            bs_fresh = (
                snap.bs_period_end is not None
                and (day_dt - snap.bs_period_end).days <= MAX_STATEMENT_STALE_DAYS
            )

            if need_pe and inc_fresh and snap.ttm_net_income is not None:
                sh_fresh = (
                    snap.adj_shares is not None
                    and snap.shares_period_end is not None
                    and (day_dt - snap.shares_period_end).days <= MAX_STATEMENT_STALE_DAYS
                )
                if sh_fresh:
                    sbars = bars_clean.get(sym, ())
                    bp = bar_ptr[sym]
                    n_bars = len(sbars)
                    while bp + 1 < n_bars and sbars[bp + 1][0] <= day:
                        bp += 1
                    bar_ptr[sym] = bp
                    if bp >= 0 and (day_dt - sbars[bp][1]).days <= MAX_BAR_LAG_DAYS:
                        assert snap.adj_shares is not None
                        mcap = sbars[bp][2] * snap.adj_shares
                        if math.isfinite(mcap) and mcap > 0.0:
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
