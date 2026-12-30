"""Institutional Screener v5 + Weekly Delta (pure domain, zero I/O, zero lookahead).

Composes strictly on top of `domain.momentum` (v4 global scoring) without mutating v4
cross-sectional Z-scores, global ranks, or O(1) streak prefix sums. All v5 hygiene filters
(point-in-time market cap, annualized volatility, overnight gap, Wilder ATR, SEC point-in-time
TTM revenue & operating cash flow, explicit sector/subindustry exclusions, and per-sector cap)
execute post-scoring in a deterministic single-bucket fail-closed pipeline.

Known limitation: `edgar_submissions.sic_description` and legacy `profile.industry` are
current-snapshot classification metadata; when `exclude_subindustries` is enabled, missing
subindustry metadata is excluded fail-closed and transparently disclosed in `warnings`.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, replace
from datetime import date
from typing import Literal

from app.domain import edgar_facts as ef
from app.domain import momentum as mom
from app.domain import share_basis as sb
from app.domain import valuation as val
from app.domain.bars import Bar
from app.domain.momentum import (
    DEFAULT_PARAMS,
    MOMENTUM_VERSION,
    SCREENER_VERSION,
    Candidate,
    ScanCoverage,
    ScanParams,
    SymbolTags,
    WeeklyStatus,
    _featured_reason,
    _matches_adr,
    _matches_scope,
    _prepare_symbol,
    _ranks_on_historical_day,
    adr20_pct,
    ann_vol_63d,
    atr14_pct,
    max_single_day_gap_pct,
    scan_v4_core,
)

__all__ = [
    "MAX_PIT_STALE_DAYS",
    "META_PARAMS",
    "MISSING_DATA_WARN_RATIO",
    "POST_SCORE_PARAMS",
    "PRE_SCORE_PARAMS",
    "SCREENER_VERSION",
    "DropReason",
    "DroppedEntry",
    "McapSource",
    "PitMetrics",
    "ScreenerResult",
    "SymbolFundamentalInputs",
    "ValuationBrief",
    "WeeklyDelta",
    "WeeklyDeltaEntry",
    "has_any_post_score_filters",
    "has_v5_filters",
    "needs_fundamental_inputs",
    "resolve_pit_metrics",
    "screen",
]

MAX_PIT_STALE_DAYS = val.MAX_STATEMENT_STALE_DAYS
MISSING_DATA_WARN_RATIO = 0.10
COVER_PAGE_SHARES_CONCEPT = "EntityCommonStockSharesOutstanding"

McapSource = Literal["sec_facts", "fmp_quarter", "valuation_snapshot"]
DropReason = Literal[
    "excluded_by_v4_filter",
    "excluded_by_sector_or_subindustry",
    "excluded_by_missing_data",
    "excluded_by_market_cap",
    "excluded_by_vol_or_gap",
    "excluded_by_fundamental",
    "excluded_by_sector_cap",
    "rank_below_top",
    "not_scored",
]

# Explicit partition of every `ScanParams` field so no new filter can bypass the weekly-delta gate.
PRE_SCORE_PARAMS: frozenset[str] = frozenset(
    {
        "min_bars",
        "strong_xl_top_k",
        "strong_theme_top_k",
        "strong_sector_min_rel_1m",
        "w_63",
        "w_126",
        "w_252",
        "streak_top_n",
        "streak_window",
        "pick_top_pool",
        "pick_count",
        "min_rel_1m",
        "high_window",
        "min_pullback_pct",
        "max_pullback_pct",
        "max_ema_gap_pct",
        "max_pullback_rvol",
        "require_volume_contraction",
        "min_price",
        "min_avg_dollar_volume",
        "earnings_blackout_days",
    }
)
POST_SCORE_PARAMS: frozenset[str] = frozenset(
    {
        "sector_scope",
        "only_pullback",
        "min_adr20_pct",
        "min_market_cap",
        "max_ann_vol",
        "max_single_day_gap_pct",
        "max_atr_pct",
        "min_ttm_revenue",
        "require_positive_ocf",
        "require_positive_net_income",
        "min_revenue_yoy_pct",
        "min_gross_margin_pct",
        "max_ttm_pe",
        "exclude_sectors",
        "exclude_subindustries",
        "per_sector_cap",
    }
)
META_PARAMS: frozenset[str] = frozenset(
    {
        "top_n",
        "delta_lookback_sessions",
        "with_valuation_brief",
    }
)


@dataclass(frozen=True, slots=True)
class SymbolFundamentalInputs:
    """Pre-loaded read-only inputs for one symbol; sliced point-in-time inside the domain."""

    financial_facts: Sequence[ef.FinancialFact] = ()
    edgar_submission: Mapping[str, object] | None = None
    legacy_fundamentals: Mapping[str, Sequence[Mapping[str, object]]] | None = None
    valuation_snapshots: Sequence[Mapping[str, object]] = ()
    estimate_snapshots: Sequence[Mapping[str, object]] = ()


@dataclass(frozen=True, slots=True)
class PitMetrics:
    """Point-in-time market cap, SEC TTM fundamentals, and subindustry metadata as of one date."""

    market_cap: float | None
    mcap_source: McapSource | None
    mcap_stale_days: int | None
    ttm_revenue: float | None
    ttm_ocf: float | None
    subindustry: str | None
    subindustry_sources: tuple[str, ...]
    ttm_net_income: float | None = None
    revenue_yoy_pct: float | None = None
    gross_margin_pct: float | None = None
    net_margin_pct: float | None = None
    ttm_pe: float | None = None
    ttm_ps: float | None = None
    ttm_fcf_yield_pct: float | None = None


@dataclass(frozen=True, slots=True)
class ValuationBrief:
    """Concise objective financial & valuation snapshot computed via `domain.valuation`."""

    business_model: val.BusinessModel
    market_cap: float | None
    mcap_source: str | None
    revenue_ttm: float | None
    revenue_yoy_pct: float | None
    gross_margin_ttm_pct: float | None
    ocf_ttm: float | None
    fcf_ttm: float | None
    fcf_yield_pct: float | None
    ttm_pe: float | None
    forward_pe_fy1: float | None
    pe_5y_pct: float | None
    pb_now: float | None
    ps_now: float | None
    ev_sales_ttm: float | None
    ev_ebitda_ttm: float | None
    peak_low_pe_trap: bool
    cfo_quality_warning: bool
    ar_outpacing_revenue_warning: bool
    facts_source: str | None
    data_date: str | None


@dataclass(frozen=True, slots=True)
class WeeklyDeltaEntry:
    symbol: str
    primary_sector: str | None
    current_rank: int
    global_rank: int
    prior_rank: int | None
    rank_change: int | None
    score: float
    pullback_ready: bool


@dataclass(frozen=True, slots=True)
class DroppedEntry:
    symbol: str
    primary_sector: str | None
    prior_rank: int
    current_rank: int | None
    drop_reason: DropReason


@dataclass(frozen=True, slots=True)
class WeeklyDelta:
    lookback_sessions: int
    as_of: str | None
    prior_as_of: str | None
    effective_top_n: int
    insufficient_history: bool
    new_weekly_entrants: tuple[WeeklyDeltaEntry, ...]
    sustained_leaders: tuple[WeeklyDeltaEntry, ...]
    pullback_ready: tuple[WeeklyDeltaEntry, ...]
    dropped_from_top: tuple[DroppedEntry, ...]


@dataclass(frozen=True, slots=True)
class ScreenerResult:
    version: str
    screener_version: str
    as_of: str | None
    strong_xl: tuple[str, ...]
    strong_themes: tuple[str, ...]
    featured_picks: tuple[Candidate, ...]
    streak_window_days: int
    candidates: tuple[Candidate, ...]
    coverage: ScanCoverage
    weekly_delta: WeeklyDelta
    valuation_briefs: dict[str, ValuationBrief]
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _FilterAudit:
    survivors: tuple[Candidate, ...]
    exclusion_reasons: dict[str, DropReason]
    excluded_by_v4_filter: int
    excluded_by_sector_or_subindustry: int
    excluded_by_missing_data: int
    excluded_by_market_cap: int
    excluded_by_vol_or_gap: int
    excluded_by_fundamental: int
    excluded_by_sector_cap: int
    denominator_d: int
    missing_mcap: int
    missing_vol_gap: int
    missing_fundamental: int
    missing_subindustry: int


def has_v5_filters(params: ScanParams) -> bool:
    """True when any Institutional Screener v5 filter or sector cap is enabled."""
    return (
        params.min_market_cap is not None
        or params.max_ann_vol is not None
        or params.max_single_day_gap_pct is not None
        or params.max_atr_pct is not None
        or params.min_ttm_revenue is not None
        or params.require_positive_ocf
        or params.require_positive_net_income
        or params.min_revenue_yoy_pct is not None
        or params.min_gross_margin_pct is not None
        or params.max_ttm_pe is not None
        or bool(params.exclude_sectors)
        or bool(params.exclude_subindustries)
        or params.per_sector_cap is not None
    )


def has_any_post_score_filters(params: ScanParams, sector: str | None = None) -> bool:
    """Single registry gate deciding whether `weekly_delta` may use the O(1) v4 fast path."""
    return (
        has_v5_filters(params)
        or params.sector_scope != "all"
        or params.only_pullback
        or params.min_adr20_pct > 0.0
        or sector is not None
    )


def needs_filter_fundamental_inputs(params: ScanParams) -> bool:
    """True when universe-level fundamental / submission / snapshot tables must be loaded."""
    return (
        params.min_market_cap is not None
        or params.min_ttm_revenue is not None
        or params.require_positive_ocf
        or params.require_positive_net_income
        or params.min_revenue_yoy_pct is not None
        or params.min_gross_margin_pct is not None
        or params.max_ttm_pe is not None
        or bool(params.exclude_subindustries)
    )


def needs_fundamental_inputs(params: ScanParams) -> bool:
    """True when SQLite fundamental / submission / snapshot tables must be loaded."""
    return needs_filter_fundamental_inputs(params) or params.with_valuation_brief


def _all_scan_param_names() -> frozenset[str]:
    return frozenset(f.name for f in fields(ScanParams))


def _finite_pos(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    else:
        pass
    num = float(raw)
    return num if math.isfinite(num) and num > 0.0 else None


def _finite_num(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    else:
        pass
    num = float(raw)
    return num if math.isfinite(num) else None


def _parse_day(raw: object) -> date | None:
    if not isinstance(raw, str) or len(raw) < 10:
        return None
    else:
        pass
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _fmp_row_known_day(row: Mapping[str, object]) -> str | None:
    """PIT knowledge date for legacy FMP quarter rows: acceptedDate -> filingDate -> date."""
    for key in ("acceptedDate", "filingDate", "date"):
        dt = _parse_day(row.get(key))
        if dt is not None:
            return dt.isoformat()
        else:
            pass
    return None


def _close_on_or_before(bars: Sequence[Bar], target_day: str) -> float | None:
    if not bars:
        return None
    else:
        pass
    dates = [b.date for b in bars]
    pos = bisect_right(dates, target_day) - 1
    if pos < 0:
        return None
    else:
        pass
    close = bars[pos].close
    return close if math.isfinite(close) and close > 0.0 else None


def _slice_bars_le(bars: Sequence[Bar], target_day: str) -> list[Bar]:
    if not bars:
        return []
    else:
        pass
    if bars[-1].date <= target_day:
        return list(bars)
    else:
        pass
    dates = [b.date for b in bars]
    pos = bisect_right(dates, target_day)
    return list(bars[:pos])


def _extract_subindustry(inputs: SymbolFundamentalInputs) -> tuple[str | None, tuple[str, ...]]:
    """Collect display subindustry & normalized source descriptions (FMP industry + SEC SIC)."""
    sources: list[str] = []
    seen: set[str] = set()
    display: str | None = None
    legacy = inputs.legacy_fundamentals
    if legacy:
        profiles = legacy.get("profile") or ()
        if profiles:
            ind_raw = profiles[0].get("industry")
            if isinstance(ind_raw, str) and ind_raw.strip():
                clean = ind_raw.strip()
                display = clean
                norm = " ".join(clean.lower().split())
                if norm not in seen:
                    seen.add(norm)
                    sources.append(norm)
                else:
                    pass
            else:
                pass
        else:
            pass
    else:
        pass

    sub = inputs.edgar_submission
    if sub is not None:
        sic_raw = sub.get("sic_description")
        if isinstance(sic_raw, str) and sic_raw.strip():
            clean = sic_raw.strip()
            if display is None:
                display = clean
            else:
                pass
            norm = " ".join(clean.lower().split())
            if norm not in seen:
                seen.add(norm)
                sources.append(norm)
            else:
                pass
        else:
            pass
    else:
        pass
    return display, tuple(sources)


def _cover_page_shares_pit(
    facts_pit: Sequence[ef.FinancialFact],
    target_dt: date,
    basis: sb.ShareBasisReport,
) -> tuple[float, int, str] | None:
    """Optional Tier-1a: cover-page `EntityCommonStockSharesOutstanding` (point-in-time instant)."""
    candidates: list[tuple[date, str, str, float]] = []
    for fact in facts_pit:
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
        if val_pos is None or end_dt is None or end_dt > target_dt:
            continue
        else:
            pass
        stale_days = (target_dt - end_dt).days
        if stale_days > MAX_PIT_STALE_DAYS:
            continue
        else:
            pass
        if sb.is_filing_blocked_by_conflict(fact.filed, basis):
            continue
        else:
            pass
        candidates.append((end_dt, fact.filed, fact.accn, val_pos))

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
    # Reject ambiguous multi-class filings with multiple distinct share rows on one cover page.
    if len(set(same_bucket)) != 1:
        return None
    else:
        pass
    factor = sb.factor_for_filing(latest_filed, basis.events)
    adj_shares = same_bucket[0] * factor
    if not math.isfinite(adj_shares) or adj_shares <= 0.0:
        return None
    else:
        return adj_shares, (target_dt - latest_end).days, latest_end.isoformat()


def _sec_ttm_flow(
    rows: Sequence[Mapping[str, object]],
    target_dt: date,
    *field_keys: str,
) -> float | None:
    """Strict 4-consecutive-quarter TTM sum with staleness guard (<= 210 days)."""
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
    if latest_end is None or latest_end > target_dt:
        return None
    else:
        pass
    if (target_dt - latest_end).days > MAX_PIT_STALE_DAYS:
        return None
    else:
        pass
    vals: list[float] = []
    for row in last4:
        found: float | None = None
        for key in field_keys:
            cand = _finite_num(row.get(key))
            if cand is not None:
                found = cand
                break
            else:
                pass
        if found is None:
            return None
        else:
            vals.append(found)
    total = math.fsum(vals)
    return total if math.isfinite(total) else None


def _sec_ttm_yoy_pct(
    rows: Sequence[Mapping[str, object]],
    target_dt: date,
    field_key: str,
) -> float | None:
    """Strict 8-consecutive-quarter TTM YoY growth % with staleness guard (<= 210 days)."""
    if len(rows) < 8:
        return None
    else:
        pass
    prev4 = rows[-8:-4]
    curr4 = rows[-4:]
    if not val._is_consecutive_4q(prev4) or not val._is_consecutive_4q(curr4):
        return None
    else:
        pass
    prev_end = _parse_day(prev4[-1].get("date"))
    curr_start = _parse_day(curr4[0].get("date"))
    latest_end = _parse_day(curr4[-1].get("date"))
    if prev_end is None or curr_start is None or latest_end is None:
        return None
    else:
        pass
    boundary_gap = (curr_start - prev_end).days
    if boundary_gap < 65 or boundary_gap > 120:
        return None
    else:
        pass
    if latest_end > target_dt or (target_dt - latest_end).days > MAX_PIT_STALE_DAYS:
        return None
    else:
        pass
    prev_vals: list[float] = []
    curr_vals: list[float] = []
    for row in prev4:
        cand = _finite_num(row.get(field_key))
        if cand is None:
            return None
        else:
            prev_vals.append(cand)
    for row in curr4:
        cand = _finite_num(row.get(field_key))
        if cand is None:
            return None
        else:
            curr_vals.append(cand)
    prev_total = math.fsum(prev_vals)
    curr_total = math.fsum(curr_vals)
    if not math.isfinite(prev_total) or not math.isfinite(curr_total) or prev_total <= 0.0:
        return None
    else:
        return round((curr_total / prev_total - 1.0) * 100.0, 2)


def resolve_pit_metrics(
    *,
    target_date: str,
    close_at_date: float,
    bars_le_date: Sequence[Bar],
    inputs: SymbolFundamentalInputs,
    share_basis: sb.ShareBasisReport | None = None,
    _cached_sec: tuple[ef.EdgarValuationBundle | None, bool, str | None] | None = None,
    _out_sec: list[tuple[ef.EdgarValuationBundle | None, bool, str | None]] | None = None,
) -> PitMetrics:
    """Resolve strictly point-in-time market cap, SEC TTM revenue/OCF, and subindustry metadata.

    - TTM Revenue & TTM OCF ONLY trust SEC `financial_facts` with `filed <= target_date`
      (de-cumulated via `domain.edgar_facts`, consecutive 4Q, <= 210 days stale).
    - Market Cap uses a strict 3-tier PIT chain (`sec_facts` -> `fmp_quarter` ->
      `valuation_snapshot`) and NEVER gates on undated `fundamentals.profile.marketCap`.
    """
    target_dt = date.fromisoformat(target_date)
    subindustry, subindustry_sources = _extract_subindustry(inputs)

    basis = (
        share_basis
        if share_basis is not None
        else sb.infer_share_basis(inputs.financial_facts, latest_bar_date=target_date)
    )
    facts_pit = [f for f in inputs.financial_facts if f.filed <= target_date]

    ttm_revenue: float | None = None
    ttm_net_income: float | None = None
    ttm_gross_profit: float | None = None
    ttm_ocf: float | None = None
    ttm_fcf: float | None = None
    revenue_yoy_pct: float | None = None
    mcap: float | None = None
    mcap_source: McapSource | None = None
    mcap_stale: int | None = None

    # Tier 1: Strictly PIT SEC financial_facts (filed <= target_date).
    if facts_pit:
        if _cached_sec is not None and _cached_sec[0] is not None:
            bundle = _cached_sec[0]
            has_cached_jump = _cached_sec[1]
            jump_cutoff = _cached_sec[2]
        else:
            bundle = ef.facts_to_valuation_fundamentals(
                facts_pit,
                as_of=target_date,
                submission=inputs.edgar_submission,
                share_basis=basis,
                include_balance=False,
                include_op_da=False,
            )
            has_cached_jump = False
            jump_cutoff = None
        inc_q = bundle.fundamentals.get("income_quarter") or ()
        cf_q = bundle.fundamentals.get("cashflow_quarter") or ()
        ttm_revenue = _sec_ttm_flow(inc_q, target_dt, "revenue")
        ttm_net_income = _sec_ttm_flow(inc_q, target_dt, "netIncome")
        ttm_gross_profit = _sec_ttm_flow(inc_q, target_dt, "grossProfit")
        ttm_ocf = _sec_ttm_flow(
            cf_q, target_dt, "operatingCashFlow", "netCashProvidedByOperatingActivities"
        )
        ttm_fcf = _sec_ttm_flow(cf_q, target_dt, "freeCashFlow")
        revenue_yoy_pct = _sec_ttm_yoy_pct(inc_q, target_dt, "revenue")

        jump_computed = has_cached_jump
        if basis.status != "conflict" and math.isfinite(close_at_date) and close_at_date > 0.0:
            cover = _cover_page_shares_pit(facts_pit, target_dt, basis)
            if not jump_computed:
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
                jump_computed = True
            else:
                pass
            if cover is not None and jump_cutoff is not None and cover[2] <= jump_cutoff:
                cover = None
            else:
                pass
            q_shares: float | None = None
            q_stale: int | None = None
            if inc_q:
                latest_inc = inc_q[-1]
                inc_day_str = str(latest_inc.get("date") or "")[:10]
                inc_dt = _parse_day(inc_day_str)
                inc_shares_filed = str(latest_inc.get("sharesFiled") or "") or None
                if (
                    inc_dt is not None
                    and inc_dt <= target_dt
                    and (target_dt - inc_dt).days <= MAX_PIT_STALE_DAYS
                    and not sb.is_filing_blocked_by_conflict(inc_shares_filed, basis)
                    and (jump_cutoff is None or inc_day_str > jump_cutoff)
                ):
                    eff_sh = sb.effective_shares(latest_inc)
                    if eff_sh is not None:
                        q_shares = eff_sh
                        q_stale = (target_dt - inc_dt).days
                    else:
                        pass
                else:
                    pass
            else:
                pass

            if cover is not None and (q_stale is None or cover[1] <= q_stale):
                mcap = close_at_date * cover[0]
                mcap_source = "sec_facts"
                mcap_stale = cover[1]
            elif q_shares is not None and q_stale is not None:
                mcap = close_at_date * q_shares
                mcap_source = "sec_facts"
                mcap_stale = q_stale
            else:
                pass
        else:
            pass
        if _out_sec is not None:
            _out_sec.append((bundle, jump_computed, jump_cutoff))
        else:
            pass
    else:
        pass

    # Tier 2: Legacy FMP quarterly income rows (`acceptedDate/filingDate <= target_date`).
    # FMP already restates historical shares for splits on fetch -> do NOT multiply by share_basis.
    if (
        mcap is None
        and inputs.legacy_fundamentals
        and math.isfinite(close_at_date)
        and close_at_date > 0.0
    ):
        raw_inc = inputs.legacy_fundamentals.get("income_quarter") or ()
        kept: list[tuple[date, Mapping[str, object]]] = []
        for row in raw_inc:
            known = _fmp_row_known_day(row)
            p_dt = _parse_day(row.get("date"))
            if known is None or p_dt is None or known > target_date or p_dt > target_dt:
                continue
            else:
                pass
            if (target_dt - p_dt).days <= MAX_PIT_STALE_DAYS:
                kept.append((p_dt, row))
            else:
                pass
        if kept:
            kept.sort(key=lambda item: item[0])
            best_dt, best_row = kept[-1]
            raw_sh = _finite_pos(best_row.get("weightedAverageShsOutDil"))
            if raw_sh is not None:
                mcap = close_at_date * raw_sh
                mcap_source = "fmp_quarter"
                mcap_stale = (target_dt - best_dt).days
            else:
                pass
        else:
            pass
    else:
        pass

    # Tier 3: Legacy `valuation_snapshots` (strictly `created_at[:10] <= target_date` & <= 210d).
    if (
        mcap is None
        and inputs.valuation_snapshots
        and math.isfinite(close_at_date)
        and close_at_date > 0.0
    ):
        snap_cands: list[tuple[date, str, Mapping[str, object]]] = []
        for snap in inputs.valuation_snapshots:
            created_dt = _parse_day(snap.get("created_at"))
            if created_dt is None or created_dt > target_dt:
                continue
            else:
                pass
            rep_dt = _parse_day(snap.get("reported_date")) or created_dt
            if rep_dt > target_dt or (target_dt - rep_dt).days > MAX_PIT_STALE_DAYS:
                continue
            else:
                pass
            payload = snap.get("payload")
            if isinstance(payload, Mapping):
                snap_cands.append((rep_dt, created_dt.isoformat(), payload))
            else:
                pass
        if snap_cands:
            snap_cands.sort(key=lambda item: (item[0], item[1]), reverse=True)
            for rep_dt, created_day, payload in snap_cands:
                # Prefer split-invariant implied shares (`snap_mcap / split_adj_close(created_day)`)
                # so subsequent stock splits never distort Tier-3 market cap when `shares` is also
                # present in raw pre-split units.
                snap_mcap = _finite_pos(payload.get("market_cap")) or _finite_pos(
                    payload.get("marketCap")
                )
                bar_snap_close = _close_on_or_before(bars_le_date, created_day)
                if snap_mcap is not None and bar_snap_close is not None:
                    implied_shares = snap_mcap / bar_snap_close
                    if math.isfinite(implied_shares) and implied_shares > 0.0:
                        mcap = close_at_date * implied_shares
                        mcap_source = "valuation_snapshot"
                        mcap_stale = (target_dt - rep_dt).days
                        break
                    else:
                        pass
                else:
                    pass
                sh = _finite_pos(payload.get("shares"))
                if sh is not None:
                    mcap = close_at_date * sh
                    mcap_source = "valuation_snapshot"
                    mcap_stale = (target_dt - rep_dt).days
                    break
                else:
                    pass
                payload_price = _finite_pos(payload.get("price"))
                if snap_mcap is not None and payload_price is not None:
                    implied_shares = snap_mcap / payload_price
                    if math.isfinite(implied_shares) and implied_shares > 0.0:
                        mcap = close_at_date * implied_shares
                        mcap_source = "valuation_snapshot"
                        mcap_stale = (target_dt - rep_dt).days
                        break
                    else:
                        pass
                else:
                    pass
        else:
            pass
    else:
        pass

    if mcap is not None and (not math.isfinite(mcap) or mcap <= 0.0):
        mcap = None
        mcap_source = None
        mcap_stale = None
    else:
        pass

    gross_margin_pct: float | None = None
    if ttm_gross_profit is not None and ttm_revenue is not None and ttm_revenue > 0.0:
        gm = ttm_gross_profit / ttm_revenue * 100.0
        gross_margin_pct = round(gm, 2) if math.isfinite(gm) else None
    else:
        pass

    net_margin_pct: float | None = None
    if ttm_net_income is not None and ttm_revenue is not None and ttm_revenue > 0.0:
        nm = ttm_net_income / ttm_revenue * 100.0
        net_margin_pct = round(nm, 2) if math.isfinite(nm) else None
    else:
        pass

    ttm_pe: float | None = None
    if mcap is not None and mcap > 0.0 and ttm_net_income is not None and ttm_net_income > 0.0:
        pe = mcap / ttm_net_income
        ttm_pe = round(pe, 2) if math.isfinite(pe) else None
    else:
        pass

    ttm_ps: float | None = None
    if mcap is not None and mcap > 0.0 and ttm_revenue is not None and ttm_revenue > 0.0:
        ps = mcap / ttm_revenue
        ttm_ps = round(ps, 2) if math.isfinite(ps) else None
    else:
        pass

    ttm_fcf_yield_pct: float | None = None
    if ttm_fcf is not None and mcap is not None and mcap > 0.0:
        fy = ttm_fcf / mcap * 100.0
        ttm_fcf_yield_pct = round(fy, 2) if math.isfinite(fy) else None
    else:
        pass

    return PitMetrics(
        market_cap=mcap,
        mcap_source=mcap_source,
        mcap_stale_days=mcap_stale,
        ttm_revenue=ttm_revenue,
        ttm_ocf=ttm_ocf,
        subindustry=subindustry,
        subindustry_sources=subindustry_sources,
        ttm_net_income=ttm_net_income,
        revenue_yoy_pct=revenue_yoy_pct,
        gross_margin_pct=gross_margin_pct,
        net_margin_pct=net_margin_pct,
        ttm_pe=ttm_pe,
        ttm_ps=ttm_ps,
        ttm_fcf_yield_pct=ttm_fcf_yield_pct,
    )


def _matches_excluded_subindustry(
    sources: Sequence[str],
    excluded_tokens: Sequence[str],
) -> bool:
    for src in sources:
        for tok in excluded_tokens:
            if tok in src:
                return True
            else:
                pass
    return False


def _filter_ranked_pool(
    *,
    ranked: Sequence[Candidate],
    pit_by_symbol: Mapping[str, PitMetrics],
    params: ScanParams,
    sector: str | None,
) -> _FilterAudit:
    """Deterministic single-bucket fail-closed post-scoring filter & per-sector cap pipeline."""
    excl_sectors = frozenset(s.strip().upper() for s in params.exclude_sectors if s.strip())
    excl_sub_tokens = tuple(
        " ".join(s.strip().lower().split()) for s in params.exclude_subindustries if s.strip()
    )

    excluded_v4 = 0
    excluded_sec_sub = 0
    excluded_missing = 0
    excluded_mcap = 0
    excluded_vol_gap = 0
    excluded_fund = 0
    excluded_cap = 0
    denom_d = 0
    miss_mcap = 0
    miss_vol_gap = 0
    miss_fund = 0
    miss_sub = 0

    exclusion_reasons: dict[str, DropReason] = {}
    sector_kept: dict[str, int] = {}
    survivors: list[Candidate] = []

    v5_active = has_v5_filters(params)
    empty_pit = PitMetrics(None, None, None, None, None, None, ())

    for cand in ranked:
        pit = pit_by_symbol.get(cand.symbol, empty_pit)
        enriched = replace(
            cand,
            market_cap=pit.market_cap,
            mcap_source=pit.mcap_source,
            ttm_revenue=pit.ttm_revenue,
            ttm_net_income=pit.ttm_net_income,
            ttm_ocf=pit.ttm_ocf,
            revenue_yoy_pct=pit.revenue_yoy_pct,
            gross_margin_pct=pit.gross_margin_pct,
            net_margin_pct=pit.net_margin_pct,
            ttm_pe=pit.ttm_pe,
            ttm_ps=pit.ttm_ps,
            ttm_fcf_yield_pct=pit.ttm_fcf_yield_pct,
            subindustry=pit.subindustry,
        )

        # 0. Existing v4 post-filters + explicit sector view filter.
        if (
            not _matches_scope(enriched, params.sector_scope)
            or (params.only_pullback and not enriched.pullback_ready)
            or not _matches_adr(enriched, params.min_adr20_pct)
            or (
                sector is not None
                and enriched.primary_sector != sector
                and sector not in enriched.theme_tags
            )
        ):
            excluded_v4 += 1
            exclusion_reasons[enriched.symbol] = "excluded_by_v4_filter"
            continue
        else:
            pass

        # 1. Explicit sector / known subindustry exclusions (zero hardcoded sector bias).
        if (
            excl_sectors
            and enriched.primary_sector is not None
            and enriched.primary_sector.upper() in excl_sectors
        ):
            excluded_sec_sub += 1
            exclusion_reasons[enriched.symbol] = "excluded_by_sector_or_subindustry"
            continue
        else:
            pass

        if excl_sub_tokens and pit.subindustry_sources:
            if _matches_excluded_subindustry(pit.subindustry_sources, excl_sub_tokens):
                excluded_sec_sub += 1
                exclusion_reasons[enriched.symbol] = "excluded_by_sector_or_subindustry"
                continue
            else:
                pass
        else:
            pass

        # 2. Fail-closed missing-data check across all enabled v5 gates.
        denom_d += 1
        any_missing = False
        if excl_sub_tokens and not pit.subindustry_sources:
            miss_sub += 1
            any_missing = True
        else:
            pass
        if (
            params.min_market_cap is not None or params.max_ttm_pe is not None
        ) and pit.market_cap is None:
            miss_mcap += 1
            any_missing = True
        else:
            pass
        vol_gap_missing = (
            (params.max_ann_vol is not None and enriched.ann_vol_63d is None)
            or (
                params.max_single_day_gap_pct is not None
                and enriched.max_single_day_gap_126d is None
            )
            or (params.max_atr_pct is not None and enriched.atr14_pct is None)
        )
        if vol_gap_missing:
            miss_vol_gap += 1
            any_missing = True
        else:
            pass
        fund_missing = (
            (params.min_ttm_revenue is not None and pit.ttm_revenue is None)
            or (params.require_positive_ocf and pit.ttm_ocf is None)
            or (params.require_positive_net_income and pit.ttm_net_income is None)
            or (params.min_revenue_yoy_pct is not None and pit.revenue_yoy_pct is None)
            or (params.min_gross_margin_pct is not None and pit.gross_margin_pct is None)
            or (params.max_ttm_pe is not None and pit.ttm_net_income is None)
        )
        if fund_missing:
            miss_fund += 1
            any_missing = True
        else:
            pass
        if any_missing:
            excluded_missing += 1
            exclusion_reasons[enriched.symbol] = "excluded_by_missing_data"
            continue
        else:
            pass

        # 3. Point-in-time market cap floor.
        if (
            params.min_market_cap is not None
            and pit.market_cap is not None
            and pit.market_cap < params.min_market_cap
        ):
            excluded_mcap += 1
            exclusion_reasons[enriched.symbol] = "excluded_by_market_cap"
            continue
        else:
            pass

        # 4. Volatility / overnight gap / Wilder ATR ceilings.
        vol_gap_fail = (
            (
                params.max_ann_vol is not None
                and enriched.ann_vol_63d is not None
                and enriched.ann_vol_63d > params.max_ann_vol
            )
            or (
                params.max_single_day_gap_pct is not None
                and enriched.max_single_day_gap_126d is not None
                and enriched.max_single_day_gap_126d > params.max_single_day_gap_pct
            )
            or (
                params.max_atr_pct is not None
                and enriched.atr14_pct is not None
                and enriched.atr14_pct > params.max_atr_pct
            )
        )
        if vol_gap_fail:
            excluded_vol_gap += 1
            exclusion_reasons[enriched.symbol] = "excluded_by_vol_or_gap"
            continue
        else:
            pass

        # 5. SEC point-in-time fundamental floors & valuation ceilings.
        pe_fail = (
            params.max_ttm_pe is not None
            and pit.market_cap is not None
            and pit.ttm_net_income is not None
            and (
                pit.ttm_net_income <= 0.0
                or (pit.market_cap / pit.ttm_net_income) > params.max_ttm_pe
            )
        )
        fund_fail = (
            (
                params.min_ttm_revenue is not None
                and pit.ttm_revenue is not None
                and pit.ttm_revenue < params.min_ttm_revenue
            )
            or (params.require_positive_ocf and pit.ttm_ocf is not None and pit.ttm_ocf <= 0.0)
            or (
                params.require_positive_net_income
                and pit.ttm_net_income is not None
                and pit.ttm_net_income <= 0.0
            )
            or (
                params.min_revenue_yoy_pct is not None
                and pit.revenue_yoy_pct is not None
                and pit.revenue_yoy_pct < params.min_revenue_yoy_pct
            )
            or (
                params.min_gross_margin_pct is not None
                and pit.gross_margin_pct is not None
                and pit.gross_margin_pct < params.min_gross_margin_pct
            )
            or pe_fail
        )
        if fund_fail:
            excluded_fund += 1
            exclusion_reasons[enriched.symbol] = "excluded_by_fundamental"
            continue
        else:
            pass

        # 6. Per-sector cap on GICS primary sector.
        sec_code = enriched.primary_sector
        if params.per_sector_cap is not None and sec_code is not None:
            if sector_kept.get(sec_code, 0) >= params.per_sector_cap:
                excluded_cap += 1
                exclusion_reasons[enriched.symbol] = "excluded_by_sector_cap"
                continue
            else:
                sector_kept[sec_code] = sector_kept.get(sec_code, 0) + 1
        else:
            pass

        dense_rank = len(survivors) + 1
        survivors.append(replace(enriched, final_rank=dense_rank if v5_active else enriched.rank))

    return _FilterAudit(
        survivors=tuple(survivors),
        exclusion_reasons=exclusion_reasons,
        excluded_by_v4_filter=excluded_v4,
        excluded_by_sector_or_subindustry=excluded_sec_sub,
        excluded_by_missing_data=excluded_missing,
        excluded_by_market_cap=excluded_mcap,
        excluded_by_vol_or_gap=excluded_vol_gap,
        excluded_by_fundamental=excluded_fund,
        excluded_by_sector_cap=excluded_cap,
        denominator_d=denom_d,
        missing_mcap=miss_mcap,
        missing_vol_gap=miss_vol_gap,
        missing_fundamental=miss_fund,
        missing_subindustry=miss_sub,
    )


def _replay_prior_survivors(
    *,
    prior_as_of: str,
    effective_as_of: str,
    symbols: Sequence[str],
    core: mom.V4CoreResult,
    prior_tags_by_symbol: Mapping[str, SymbolTags],
    earnings_by_symbol: Mapping[str, Sequence[str]],
    earnings_coverage: tuple[str, str] | None,
    fundamentals_by_symbol: Mapping[str, SymbolFundamentalInputs],
    share_basis_by_symbol: Mapping[str, sb.ShareBasisReport],
    sec_cache_by_symbol: Mapping[str, tuple[ef.EdgarValuationBundle | None, bool, str | None]],
    params: ScanParams,
    sector: str | None,
) -> tuple[list[tuple[str, int, str | None]], dict[str, int]]:
    """Replay identical post-score filters & per_sector_cap at `prior_as_of` without lookahead.

    Reuses O(1) v4 historical ranks (`ranks_by_date[prior_as_of]` or `_ranks_on_historical_day`)
    and evaluates only the post-score gates on bars & SEC facts truncated to `<= prior_as_of`.
    """
    prev_ranks = core.ranks_by_date.get(prior_as_of)
    if prev_ranks is None:
        prev_ranks = _ranks_on_historical_day(prior_as_of, symbols, core.fast_by_symbol, params)
    else:
        pass
    if not prev_ranks:
        return [], {}
    else:
        pass

    ordered_syms = sorted(prev_ranks, key=lambda sym: (prev_ranks[sym], sym))
    default_tag = SymbolTags(None, (), None, (), False, False, False, ())

    # Fast path: when zero post-score filters are active, filtered order == global v4 order.
    if not has_any_post_score_filters(params, sector):
        return (
            [
                (sym, pos, prior_tags_by_symbol.get(sym, default_tag).primary_sector)
                for pos, sym in enumerate(ordered_syms, start=1)
            ],
            prev_ranks,
        )
    else:
        pass

    # Slow path: build lightweight prior candidates strictly sliced <= prior_as_of.
    prior_bench_bars = _slice_bars_le(core.bench_filtered, prior_as_of)
    prior_bench_series = [(b.date, b.close) for b in prior_bench_bars]
    need_fund = needs_fundamental_inputs(params)
    need_vol = params.max_ann_vol is not None
    need_gap = params.max_single_day_gap_pct is not None
    need_atr = params.max_atr_pct is not None
    need_adr = params.min_adr20_pct > 0.0

    prior_cands: list[Candidate] = []
    prior_pit: dict[str, PitMetrics] = {}

    for sym in ordered_syms:
        tags = prior_tags_by_symbol.get(sym, default_tag)
        bars_le = _slice_bars_le(core.checked_bars_by_symbol.get(sym, ()), prior_as_of)
        if not bars_le or bars_le[-1].date != prior_as_of:
            continue
        else:
            pass
        close = bars_le[-1].close
        pb_ready = False
        if params.only_pullback:
            prep, _ = _prepare_symbol(
                symbol=sym,
                usable=bars_le,
                benchmark=prior_bench_series,
                tags=tags,
                as_of=prior_as_of,
                earnings_dates=earnings_by_symbol.get(sym, ()),
                earnings_coverage=earnings_coverage,
                params=params,
            )
            pb_ready = prep.pullback_ready if prep is not None else False
        else:
            pass

        sym_adr = adr20_pct(bars_le) if need_adr else None
        sym_atr = atr14_pct(bars_le) if need_atr else None
        sym_vol = ann_vol_63d(bars_le) if need_vol else None
        sym_gap = max_single_day_gap_pct(bars_le) if need_gap else None

        if need_fund:
            sym_inputs = fundamentals_by_symbol.get(sym, SymbolFundamentalInputs())
            cached_sec = sec_cache_by_symbol.get(sym)
            if cached_sec is not None and any(
                prior_as_of < f.filed <= effective_as_of for f in sym_inputs.financial_facts
            ):
                cached_sec = None
            else:
                pass
            prior_pit[sym] = resolve_pit_metrics(
                target_date=prior_as_of,
                close_at_date=close,
                bars_le_date=bars_le,
                inputs=sym_inputs,
                share_basis=share_basis_by_symbol.get(sym),
                _cached_sec=cached_sec,
            )
        else:
            pass

        prior_cands.append(
            Candidate(
                symbol=sym,
                as_of=prior_as_of,
                rank=prev_ranks[sym],
                close=close,
                primary_sector=tags.primary_sector,
                sector_rank=None,
                sector_total=None,
                theme_tags=tags.theme_tags,
                strong_xl=tags.strong_xl,
                strong_themes=tags.strong_themes,
                strong_sectors=tags.strong_sectors,
                in_strong_xl=tags.in_strong_xl,
                in_strong_theme=tags.in_strong_theme,
                in_strong_sector=tags.in_strong_sector,
                trend_state="多头",
                ema10=close,
                ema20=close,
                ema50=close,
                ma200=close,
                rel_1m=None,
                rel_3m=None,
                pullback_pct=0.0,
                ema_gap_pct=0.0,
                rvol_5d=None,
                avg_dollar_volume_20d=None,
                next_earnings=None,
                days_to_earnings=None,
                earnings_status="unknown",
                z_63d=None,
                z_126d=None,
                z_252d=None,
                r2_126d=None,
                downside_vol=None,
                z_composite=0.0,
                momentum_rank_pct=0.0,
                score=1.0,
                rank_change_1d=None,
                rank_change_5d=None,
                streak_days=0,
                days_in_top_20d=0,
                is_new_entry=False,
                pullback_ready=pb_ready,
                pullback_reasons=(),
                is_featured=False,
                featured_rank=None,
                featured_reason=None,
                adr20_pct=sym_adr,
                atr14_pct=sym_atr,
                ann_vol_63d=sym_vol,
                max_single_day_gap_126d=sym_gap,
            )
        )

    audit = _filter_ranked_pool(
        ranked=prior_cands,
        pit_by_symbol=prior_pit,
        params=params,
        sector=sector,
    )
    return (
        [
            (c.symbol, c.final_rank or idx, c.primary_sector)
            for idx, c in enumerate(audit.survivors, start=1)
        ],
        prev_ranks,
    )


def _pit_estimates_from_snapshots(
    snapshots: Sequence[Mapping[str, object]],
    as_of: str,
) -> list[dict[str, object]]:
    latest_by_fy: dict[str, Mapping[str, object]] = {}
    for snap in snapshots:
        fy_raw = snap.get("fiscal_year_end")
        day_raw = snap.get("snapshot_date")
        if not isinstance(fy_raw, str) or not isinstance(day_raw, str):
            continue
        else:
            pass
        fy = fy_raw[:10]
        day = day_raw[:10]
        if day > as_of:
            continue
        else:
            pass
        prev = latest_by_fy.get(fy)
        if prev is None or day >= str(prev.get("snapshot_date", ""))[:10]:
            latest_by_fy[fy] = snap
        else:
            pass
    return [
        {
            "date": fy,
            "epsAvg": latest_by_fy[fy].get("eps_avg"),
            "revenueAvg": latest_by_fy[fy].get("revenue_avg"),
            "numAnalystsEps": latest_by_fy[fy].get("num_analysts_eps"),
        }
        for fy in sorted(latest_by_fy)
    ]


CYCLE_SECTORS = frozenset({"Energy", "Basic Materials", "Materials", "Industrials"})
CYCLE_INDUSTRY_KEYWORDS = (
    "memory",
    "oil",
    "gas",
    "mining",
    "steel",
    "copper",
    "chemical",
    "coal",
    "agriculture",
    "shipping",
    "marine",
    "airline",
    "auto manufacturers",
    "aluminum",
    "metals",
    "fertilizer",
)
SAAS_INDUSTRY_KEYWORDS = (
    "software",
    "cloud",
    "internet",
    "saas",
    "cybersecurity",
    "data center",
    "information technology services",
)


def _classify_brief_model(
    *,
    listed_days: int,
    eps_ttm: float | None,
    eps_fy1: float | None,
    eps_fy2: float | None,
    revenue_yoy_pct: float | None,
    capex_to_revenue_pct: float | None,
    sector: str | None,
    industry: str | None,
) -> val.BusinessModel:
    if listed_days < 2 * 252:
        return "new"
    else:
        pass
    eps_values = [x for x in (eps_ttm, eps_fy1, eps_fy2) if x is not None]
    if eps_values and not any(x > 0.0 for x in eps_values):
        return "new"
    else:
        pass
    ind_low = (industry or "").strip().lower()
    if (sector or "").strip() in CYCLE_SECTORS or any(
        kw in ind_low for kw in CYCLE_INDUSTRY_KEYWORDS
    ):
        return "cycle"
    else:
        pass
    is_saas_ind = any(kw in ind_low for kw in SAAS_INDUSTRY_KEYWORDS)
    high_growth = revenue_yoy_pct is not None and revenue_yoy_pct >= 15.0
    high_capex = capex_to_revenue_pct is not None and capex_to_revenue_pct >= 18.0
    if (is_saas_ind and (high_growth or (capex_to_revenue_pct or 0.0) >= 12.0)) or (
        high_capex and high_growth
    ):
        return "saas_capex"
    else:
        return "growth"


def _detect_brief_trap(
    *,
    model: val.BusinessModel,
    pb_5y_pct: float | None,
    gross_margin_5y_pct: float | None,
    pe_5y_pct: float | None,
    forward_pe_fy1: float | None,
    ttm_pe: float | None,
    normalized_pe: float | None,
) -> bool:
    if model != "cycle":
        return False
    else:
        pass
    peak = (pb_5y_pct is not None and pb_5y_pct >= 75.0) or (
        gross_margin_5y_pct is not None and gross_margin_5y_pct >= 75.0
    )
    if not peak:
        return False
    else:
        pass
    active_pe = forward_pe_fy1 if forward_pe_fy1 is not None else ttm_pe
    return (pe_5y_pct is not None and pe_5y_pct <= 35.0) or (
        active_pe is not None
        and normalized_pe is not None
        and normalized_pe > 0.0
        and active_pe <= normalized_pe * 0.75
    )


def _build_valuation_brief(
    *,
    symbol: str,
    as_of: str,
    bars: Sequence[Bar],
    inputs: SymbolFundamentalInputs,
    pit: PitMetrics,
    share_basis: sb.ShareBasisReport,
    risk_free: float | None,
    fx_bars_by_pair: Mapping[str, Sequence[Bar]],
    earnings_dates: Sequence[str],
    earnings_coverage: tuple[str, str] | None,
) -> ValuationBrief:
    """Build concise objective financial/valuation brief strictly via `domain.valuation`."""
    facts_pit = [f for f in inputs.financial_facts if f.filed <= as_of]
    facts_source: str | None = None
    legacy_f = dict(inputs.legacy_fundamentals) if inputs.legacy_fundamentals else {}
    snap_estimates = _pit_estimates_from_snapshots(inputs.estimate_snapshots, as_of)

    if facts_pit:
        bundle = ef.facts_to_valuation_fundamentals(
            facts_pit,
            as_of=as_of,
            submission=inputs.edgar_submission,
            legacy_profile=legacy_f.get("profile") if legacy_f else None,
            estimates=snap_estimates,
            price_target=legacy_f.get("price_target") if legacy_f else None,
            share_basis=share_basis,
        )
        fundamentals: Mapping[str, Sequence[Mapping[str, object]]] = bundle.fundamentals
        facts_source = bundle.facts_source_label
    elif legacy_f:
        fundamentals = dict(legacy_f)
        if snap_estimates:
            fundamentals = {**legacy_f, "estimates": snap_estimates}
        else:
            pass
        facts_source = "FMP 历史快照"
    else:
        fundamentals = {}
        facts_source = None

    facts = val.analyze_symbol(
        symbol=symbol,
        name=None,
        bars=bars,
        fundamentals=fundamentals,
        estimate_snapshots=inputs.estimate_snapshots,
        risk_free=risk_free,
        fx_bars_by_pair=fx_bars_by_pair,
        earnings_dates=earnings_dates,
        earnings_coverage=earnings_coverage,
        as_of=as_of,
        share_basis=share_basis,
    )
    if pit.market_cap is not None:
        brief_mcap: float | None = pit.market_cap
        brief_mcap_source: str | None = pit.mcap_source
    elif facts.market_cap is not None:
        brief_mcap = facts.market_cap
        brief_mcap_source = "valuation_fallback"
    else:
        brief_mcap = None
        brief_mcap_source = None

    brief_model = _classify_brief_model(
        listed_days=len([b for b in bars if b.date <= as_of]),
        eps_ttm=facts.eps_ttm,
        eps_fy1=facts.eps_fy1,
        eps_fy2=facts.eps_fy2,
        revenue_yoy_pct=facts.revenue_yoy_pct,
        capex_to_revenue_pct=facts.capex_to_revenue_pct,
        sector=facts.sector,
        industry=facts.industry,
    )
    brief_trap = _detect_brief_trap(
        model=brief_model,
        pb_5y_pct=facts.pb_5y.percentile_5y,
        gross_margin_5y_pct=facts.gross_margin_5y_pct,
        pe_5y_pct=facts.pe_5y.percentile_5y,
        forward_pe_fy1=facts.forward_pe_fy1,
        ttm_pe=facts.ttm_pe,
        normalized_pe=facts.normalized_pe,
    )
    shown_ttm_pe = None if brief_model == "new" else facts.ttm_pe
    shown_fwd_pe_fy1 = None if brief_model == "new" else facts.forward_pe_fy1

    return ValuationBrief(
        business_model=brief_model,
        market_cap=brief_mcap,
        mcap_source=brief_mcap_source,
        revenue_ttm=pit.ttm_revenue if pit.ttm_revenue is not None else facts.revenue_ttm,
        revenue_yoy_pct=facts.revenue_yoy_pct,
        gross_margin_ttm_pct=facts.gross_margin_ttm_pct,
        ocf_ttm=pit.ttm_ocf if pit.ttm_ocf is not None else facts.ocf_ttm,
        fcf_ttm=facts.fcf_ttm,
        fcf_yield_pct=facts.fcf_yield_pct,
        ttm_pe=shown_ttm_pe,
        forward_pe_fy1=shown_fwd_pe_fy1,
        pe_5y_pct=facts.pe_5y.percentile_5y,
        pb_now=facts.pb_now,
        ps_now=facts.ps_now,
        ev_sales_ttm=facts.ev_sales_ttm,
        ev_ebitda_ttm=facts.ev_ebitda_ttm,
        peak_low_pe_trap=brief_trap,
        cfo_quality_warning=facts.quality_4q.cfo_quality_warning,
        ar_outpacing_revenue_warning=facts.quality_4q.ar_outpacing_revenue_warning,
        facts_source=facts_source,
        data_date=facts.data_date,
    )


def build_valuation_briefs(
    *,
    candidates: Sequence[Candidate],
    as_of: str,
    bars_by_symbol: Mapping[str, Sequence[Bar]],
    fundamentals_by_symbol: Mapping[str, SymbolFundamentalInputs],
    earnings_by_symbol: Mapping[str, Sequence[str]],
    earnings_coverage: tuple[str, str] | None,
    risk_free: float | None = None,
    fx_bars_by_pair: Mapping[str, Sequence[Bar]] | None = None,
    pit_by_symbol: Mapping[str, PitMetrics] | None = None,
    share_basis_by_symbol: Mapping[str, sb.ShareBasisReport] | None = None,
) -> dict[str, ValuationBrief]:
    """Build strictly one-way on-demand valuation briefs for final returned candidates.

    Accepts full 5-year bars (`<= as_of`) so `pe_5y_pct` matches `domain/valuation.py`
    without loading 5-year bar history for the entire 500-stock momentum universe.
    """
    briefs: dict[str, ValuationBrief] = {}
    if not candidates:
        return briefs
    else:
        pass
    fx_map = fx_bars_by_pair or {}
    pit_map = pit_by_symbol or {}
    basis_map = share_basis_by_symbol or {}

    for c in candidates:
        sym = c.symbol
        sym_inputs = fundamentals_by_symbol.get(sym, SymbolFundamentalInputs())
        raw_bars = bars_by_symbol.get(sym, ())
        bars_le = _slice_bars_le(sorted(raw_bars, key=lambda b: b.date), as_of)
        basis = basis_map.get(sym)
        if basis is None:
            basis = sb.infer_share_basis(sym_inputs.financial_facts, latest_bar_date=as_of)
        else:
            pass
        pit = pit_map.get(sym)
        if pit is None:
            pit = resolve_pit_metrics(
                target_date=as_of,
                close_at_date=c.close,
                bars_le_date=bars_le,
                inputs=sym_inputs,
                share_basis=basis,
            )
        else:
            pass
        briefs[sym] = _build_valuation_brief(
            symbol=sym,
            as_of=as_of,
            bars=bars_le,
            inputs=sym_inputs,
            pit=pit,
            share_basis=basis,
            risk_free=risk_free,
            fx_bars_by_pair=fx_map,
            earnings_dates=earnings_by_symbol.get(sym, ()),
            earnings_coverage=earnings_coverage,
        )
    return briefs


def screen(
    *,
    symbols: Sequence[str],
    bars_by_symbol: Mapping[str, Sequence[Bar]],
    benchmark_bars: Sequence[Bar],
    tags_by_symbol: Mapping[str, SymbolTags],
    strong_xl: Sequence[str],
    strong_themes: Sequence[str],
    earnings_by_symbol: Mapping[str, Sequence[str]],
    earnings_coverage: tuple[str, str] | None,
    as_of: str | None = None,
    params: ScanParams = DEFAULT_PARAMS,
    sector: str | None = None,
    fundamentals_by_symbol: Mapping[str, SymbolFundamentalInputs] | None = None,
    prior_tags_by_symbol: Mapping[str, SymbolTags] | None = None,
    risk_free: float | None = None,
    fx_bars_by_pair: Mapping[str, Sequence[Bar]] | None = None,
    brief_bars_by_symbol: Mapping[str, Sequence[Bar]] | None = None,
) -> ScreenerResult:
    """Run Institutional Screener v5 + Weekly Delta on top of v4 global momentum scoring."""
    core = scan_v4_core(
        symbols=symbols,
        bars_by_symbol=bars_by_symbol,
        benchmark_bars=benchmark_bars,
        tags_by_symbol=tags_by_symbol,
        strong_xl=strong_xl,
        strong_themes=strong_themes,
        earnings_by_symbol=earnings_by_symbol,
        earnings_coverage=earnings_coverage,
        as_of=as_of,
        params=params,
    )
    effective_top = params.top_n if params.top_n > 0 else params.streak_top_n

    if core.effective_as_of is None:
        empty_cov = ScanCoverage(
            universe_count=len(symbols),
            evaluated_count=0,
            insufficient_history_count=len(symbols),
            tagged_count=0,
            untagged_count=len(symbols),
            pullback_ready_count=0,
            strong_xl_count=0,
            strong_theme_count=0,
            uptrend_count=0,
            broken_count=0,
            new_entry_count=0,
            featured_pick_count=0,
            survivorship_bias_disclosed=True,
        )
        empty_delta = WeeklyDelta(
            lookback_sessions=params.delta_lookback_sessions,
            as_of=None,
            prior_as_of=None,
            effective_top_n=effective_top,
            insufficient_history=True,
            new_weekly_entrants=(),
            sustained_leaders=(),
            pullback_ready=(),
            dropped_from_top=(),
        )
        return ScreenerResult(
            version=MOMENTUM_VERSION,
            screener_version=SCREENER_VERSION,
            as_of=None,
            strong_xl=tuple(strong_xl),
            strong_themes=tuple(strong_themes),
            featured_picks=(),
            streak_window_days=0,
            candidates=(),
            coverage=empty_cov,
            weekly_delta=empty_delta,
            valuation_briefs={},
            warnings=core.warnings,
        )
    else:
        pass

    effective_as_of = core.effective_as_of
    fund_map = fundamentals_by_symbol or {}
    need_fund = needs_fundamental_inputs(params)

    share_basis_by_symbol: dict[str, sb.ShareBasisReport] = {}
    pit_by_symbol: dict[str, PitMetrics] = {}
    sec_cache_by_symbol: dict[str, tuple[ef.EdgarValuationBundle | None, bool, str | None]] = {}

    if need_fund:
        for cand in core.all_ranked:
            sym = cand.symbol
            sym_inputs = fund_map.get(sym, SymbolFundamentalInputs())
            basis = sb.infer_share_basis(
                sym_inputs.financial_facts, latest_bar_date=effective_as_of
            )
            share_basis_by_symbol[sym] = basis
            out_sec: list[tuple[ef.EdgarValuationBundle | None, bool, str | None]] = []
            pit_by_symbol[sym] = resolve_pit_metrics(
                target_date=effective_as_of,
                close_at_date=cand.close,
                bars_le_date=core.checked_bars_by_symbol.get(sym, ()),
                inputs=sym_inputs,
                share_basis=basis,
                _out_sec=out_sec,
            )
            if out_sec:
                sec_cache_by_symbol[sym] = out_sec[0]
            else:
                pass
    else:
        pass

    audit = _filter_ranked_pool(
        ranked=core.all_ranked,
        pit_by_symbol=pit_by_symbol,
        params=params,
        sector=sector,
    )

    # Re-evaluate featured picks strictly from v5 survivors when v5 filters are active.
    v5_active = has_v5_filters(params)
    if v5_active:
        survivor_base = [
            replace(c, is_featured=False, featured_rank=None, featured_reason=None)
            for c in audit.survivors
        ]
        pick_pool = [
            c
            for c in survivor_base
            if (c.final_rank or 0) <= params.pick_top_pool and c.pullback_ready
        ]
        pick_pool.sort(key=lambda c: (not c.in_strong_xl, -c.score, c.symbol))
        picked_map: dict[str, tuple[int, str]] = {
            c.symbol: (pos, _featured_reason(c))
            for pos, c in enumerate(pick_pool[: params.pick_count], start=1)
        }
        survivors: list[Candidate] = [
            replace(
                c,
                is_featured=True,
                featured_rank=picked_map[c.symbol][0],
                featured_reason=picked_map[c.symbol][1],
            )
            if c.symbol in picked_map
            else c
            for c in survivor_base
        ]
        featured_picks = tuple(
            sorted((c for c in survivors if c.is_featured), key=lambda c: c.featured_rank or 0)
        )
    else:
        survivors = list(audit.survivors)
        featured_picks = core.featured_picks

    # Weekly delta: compare current effective_top vs identical-parameter prior_as_of effective_top.
    prior_idx = len(core.bench_filtered) - 1 - params.delta_lookback_sessions
    prior_as_of: str | None = core.bench_filtered[prior_idx].date if prior_idx >= 0 else None

    if prior_as_of is None:
        weekly_delta = WeeklyDelta(
            lookback_sessions=params.delta_lookback_sessions,
            as_of=effective_as_of,
            prior_as_of=None,
            effective_top_n=effective_top,
            insufficient_history=True,
            new_weekly_entrants=(),
            sustained_leaders=(),
            pullback_ready=(),
            dropped_from_top=(),
        )
        annotated_survivors = survivors
    else:
        prior_tags = prior_tags_by_symbol if prior_tags_by_symbol is not None else tags_by_symbol
        if need_fund:
            # Ensure share_basis exists for any prior-ranked symbol not in current all_ranked.
            prev_rank_probe = core.ranks_by_date.get(prior_as_of)
            if prev_rank_probe is None:
                prev_rank_probe = _ranks_on_historical_day(
                    prior_as_of, symbols, core.fast_by_symbol, params
                )
            else:
                pass
            for sym in prev_rank_probe:
                if sym not in share_basis_by_symbol:
                    sym_inputs = fund_map.get(sym, SymbolFundamentalInputs())
                    share_basis_by_symbol[sym] = sb.infer_share_basis(
                        sym_inputs.financial_facts, latest_bar_date=effective_as_of
                    )
                else:
                    pass
        else:
            pass

        prev_survivors, prev_global_ranks = _replay_prior_survivors(
            prior_as_of=prior_as_of,
            effective_as_of=effective_as_of,
            symbols=symbols,
            core=core,
            prior_tags_by_symbol=prior_tags,
            earnings_by_symbol=earnings_by_symbol,
            earnings_coverage=earnings_coverage,
            fundamentals_by_symbol=fund_map,
            share_basis_by_symbol=share_basis_by_symbol,
            sec_cache_by_symbol=sec_cache_by_symbol,
            params=params,
            sector=sector,
        )
        prev_all_rank = {sym: r for sym, r, _ in prev_survivors} if v5_active else prev_global_ranks
        prev_top = prev_survivors[:effective_top]
        prev_top_rank = {sym: r for sym, r, _ in prev_top}

        curr_top = survivors[:effective_top]
        curr_top_syms = {c.symbol for c in curr_top}
        curr_survivor_rank = {c.symbol: (c.final_rank or idx) for idx, c in enumerate(survivors, 1)}

        new_entrants: list[WeeklyDeltaEntry] = []
        sustained: list[WeeklyDeltaEntry] = []
        pb_ready_entries: list[WeeklyDeltaEntry] = []

        for c in curr_top:
            cur_r = c.final_rank or c.rank
            pr = prev_all_rank.get(c.symbol)
            chg = (pr - cur_r) if pr is not None else None
            entry = WeeklyDeltaEntry(
                symbol=c.symbol,
                primary_sector=c.primary_sector,
                current_rank=cur_r,
                global_rank=c.rank,
                prior_rank=pr,
                rank_change=chg,
                score=c.score,
                pullback_ready=c.pullback_ready,
            )
            if c.symbol in prev_top_rank:
                sustained.append(entry)
            else:
                new_entrants.append(entry)
            if c.pullback_ready:
                pb_ready_entries.append(entry)
            else:
                pass

        dropped: list[DroppedEntry] = []
        for sym, prev_r, prev_sec in prev_top:
            if sym in curr_top_syms:
                continue
            else:
                pass
            if sym in curr_survivor_rank:
                cur_rank_opt: int | None = curr_survivor_rank[sym]
                reason: DropReason = "rank_below_top"
            elif sym in audit.exclusion_reasons:
                cur_rank_opt = None
                reason = audit.exclusion_reasons[sym]
            else:
                cur_rank_opt = None
                reason = "not_scored"
            dropped.append(
                DroppedEntry(
                    symbol=sym,
                    primary_sector=prev_sec,
                    prior_rank=prev_r,
                    current_rank=cur_rank_opt,
                    drop_reason=reason,
                )
            )

        weekly_delta = WeeklyDelta(
            lookback_sessions=params.delta_lookback_sessions,
            as_of=effective_as_of,
            prior_as_of=prior_as_of,
            effective_top_n=effective_top,
            insufficient_history=False,
            new_weekly_entrants=tuple(new_entrants),
            sustained_leaders=tuple(sustained),
            pullback_ready=tuple(pb_ready_entries),
            dropped_from_top=tuple(dropped),
        )

        annotated_survivors = []
        for c in survivors:
            pr = prev_all_rank.get(c.symbol)
            if c.symbol in curr_top_syms:
                status: WeeklyStatus | None = (
                    "sustained_leader" if c.symbol in prev_top_rank else "new_entrant"
                )
            else:
                status = None
            annotated_survivors.append(replace(c, weekly_status=status, prior_rank=pr))

        annotated_by_sym = {c.symbol: c for c in annotated_survivors}
        featured_picks = tuple(annotated_by_sym.get(c.symbol, c) for c in featured_picks)

    chosen = annotated_survivors[: params.top_n] if params.top_n > 0 else annotated_survivors

    # On-demand valuation brief: computed strictly on final returned candidates, one-way only.
    if params.with_valuation_brief and chosen:
        bars_for_briefs = (
            brief_bars_by_symbol
            if brief_bars_by_symbol is not None
            else core.checked_bars_by_symbol
        )
        briefs = build_valuation_briefs(
            candidates=chosen,
            as_of=effective_as_of,
            bars_by_symbol=bars_for_briefs,
            fundamentals_by_symbol=fund_map,
            earnings_by_symbol=earnings_by_symbol,
            earnings_coverage=earnings_coverage,
            risk_free=risk_free,
            fx_bars_by_pair=fx_bars_by_pair,
            pit_by_symbol=pit_by_symbol,
            share_basis_by_symbol=share_basis_by_symbol,
        )
    else:
        briefs = {}

    warnings = list(core.warnings)
    if params.exclude_subindustries and audit.missing_subindustry > 0:
        warnings.append(
            f"子行业元数据缺失：{audit.missing_subindustry}/{audit.denominator_d} 只标的"
            "缺少行业/SIC 描述，已按保守原则（fail-closed）剔除"
        )
    else:
        pass
    if audit.denominator_d > 0:
        miss_ratio = audit.excluded_by_missing_data / audit.denominator_d
        if miss_ratio > MISSING_DATA_WARN_RATIO:
            parts: list[str] = []
            if audit.missing_mcap > 0:
                parts.append(f"市值缺失 {audit.missing_mcap}")
            else:
                pass
            if audit.missing_fundamental > 0:
                parts.append(f"SEC 财报缺失 {audit.missing_fundamental}")
            else:
                pass
            if audit.missing_vol_gap > 0:
                parts.append(f"波动/跳空/ATR 缺失 {audit.missing_vol_gap}")
            else:
                pass
            if audit.missing_subindustry > 0:
                parts.append(f"子行业缺失 {audit.missing_subindustry}")
            else:
                pass
            detail_txt = "、".join(parts)
            warnings.append(
                f"机构卫生过滤数据缺失超过 10%：{audit.excluded_by_missing_data}/"
                f"{audit.denominator_d}（{miss_ratio * 100.0:.1f}%）只标的已保守剔除"
                f"（{detail_txt}）"
            )
        else:
            pass
    else:
        pass

    ranked = core.all_ranked
    coverage = ScanCoverage(
        universe_count=len(symbols),
        evaluated_count=core.evaluated_count,
        insufficient_history_count=core.insufficient_history_count,
        tagged_count=core.tagged_count,
        untagged_count=core.untagged_count,
        pullback_ready_count=sum(1 for c in ranked if c.pullback_ready),
        strong_xl_count=sum(1 for c in ranked if c.in_strong_xl),
        strong_theme_count=sum(1 for c in ranked if c.in_strong_theme),
        uptrend_count=sum(1 for c in ranked if c.trend_state == "多头"),
        broken_count=sum(1 for c in ranked if c.trend_state == "破位"),
        new_entry_count=sum(1 for c in ranked if c.is_new_entry),
        featured_pick_count=len(featured_picks),
        excluded_by_market_cap=audit.excluded_by_market_cap,
        excluded_by_vol_or_gap=audit.excluded_by_vol_or_gap,
        excluded_by_fundamental=audit.excluded_by_fundamental,
        excluded_by_missing_data=audit.excluded_by_missing_data,
        excluded_by_sector_or_subindustry=audit.excluded_by_sector_or_subindustry,
        excluded_by_sector_cap=audit.excluded_by_sector_cap,
        survivorship_bias_disclosed=True,
    )

    return ScreenerResult(
        version=MOMENTUM_VERSION,
        screener_version=SCREENER_VERSION,
        as_of=effective_as_of,
        strong_xl=tuple(strong_xl),
        strong_themes=tuple(strong_themes),
        featured_picks=featured_picks,
        streak_window_days=len(core.trail_dates),
        candidates=tuple(chosen),
        coverage=coverage,
        weekly_delta=weekly_delta,
        valuation_briefs=briefs,
        warnings=tuple(warnings),
    )
