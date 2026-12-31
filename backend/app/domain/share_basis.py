"""Pure-domain SEC EDGAR share-basis & stock-split alignment (zero I/O).

TradingBoard stores split-adjusted daily bars (`daily_bars.close`, adjusted to today's share
count without dividend adjustment) and has no separate splits table. SEC EDGAR total dollar
figures (`Revenues`, `NetIncomeLoss`, `StockholdersEquity`, `LongTermDebt`, `Cash`) are
split-invariant, whereas `WeightedAverageNumberOfDilutedSharesOutstanding` is retroactively
restated under ASC 260 only inside comparative filing windows (~2–3 years).

This module extracts verified split ratios strictly from same-period ASC 260 restatements
across filings in `financial_facts` (never treating M&A share issuances as splits) so pre-split
quarterly share counts can be expressed on today's split-adjusted unit basis:

    (P_raw / k) * (S_old * k) / TotalMetric = P_raw * S_old / TotalMetric

Unexplained consecutive-quarter step jumps matching classic split ratios are NEVER silently
adjusted; they raise an explicit cutoff so affected older segments return `null` (`N/A`).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

SEC_FORMS: frozenset[str] = frozenset({"10-K", "10-Q", "10-K/A", "10-Q/A"})
SHARE_CONCEPTS: tuple[str, ...] = (
    "WeightedAverageNumberOfDilutedSharesOutstanding",
    "WeightedAverageNumberOfShareOutstandingBasicAndDiluted",
    "WeightedAverageNumberOfSharesOutstandingBasic",
)
EPS_CONCEPTS: tuple[str, ...] = (
    "EarningsPerShareDiluted",
    "EarningsPerShareBasicAndDiluted",
    "EarningsPerShareBasic",
)
NET_INCOME_CONCEPTS: tuple[str, ...] = (
    "NetIncomeLoss",
    "NetIncomeLossAvailableToCommonStockholdersBasic",
    "ProfitLoss",
)
_SHARE_CONCEPT_SET: frozenset[str] = frozenset(SHARE_CONCEPTS)
_EPS_RANK_MAP: dict[str, int] = {name: idx for idx, name in enumerate(EPS_CONCEPTS)}
_NI_RANK_MAP: dict[str, int] = {name: idx for idx, name in enumerate(NET_INCOME_CONCEPTS)}

# Duration bounds matching `domain/edgar_facts.py` (Q, 6M YTD, 9M YTD, FY).
_VALID_DURATION_RANGES: tuple[tuple[int, int], ...] = (
    (70, 110),
    (155, 205),
    (245, 295),
    (340, 385),
)

RESTATEMENT_NOISE_BAND = 0.01
RESTATEMENT_SNAP_TOL = 0.01
EPS_CROSSCHECK_TOL = 0.02
EPS_PENNY_ROUNDING_HALF = 0.0055
EPS_MIN_ABS = 0.05
MAX_CLEAN_FRACTION_DENOM = 21

# Classic stock split ratios used solely for unexplained step-jump alarms (never auto-adjusted).
# Deliberately excludes arbitrary fractions such as 8/5 (1.6x) so M&A equity issuances do not
# trigger false split-break alarms.
_CLASSIC_SPLIT_RATIOS: tuple[tuple[int, int], ...] = (
    (3, 2),
    (5, 2),
    (2, 1),
    (3, 1),
    (4, 1),
    (5, 1),
    (6, 1),
    (7, 1),
    (8, 1),
    (10, 1),
    (15, 1),
    (20, 1),
    (25, 1),
    (30, 1),
    (40, 1),
    (50, 1),
)
# High-multiple classic split ratios above `MAX_CLEAN_FRACTION_DENOM` (e.g. 25:1, 50:1), snapped
# strictly at `RESTATEMENT_SNAP_TOL` (1%) only when no smaller clean fraction matches.
_EXTENDED_CLASSIC_SPLIT_RATIOS: tuple[tuple[int, int], ...] = (
    (25, 1),
    (30, 1),
    (40, 1),
    (50, 1),
)
STEP_JUMP_SNAP_TOL = 0.02

ShareBasisStatus = Literal["verified", "unverified_after_filing", "conflict", "no_edgar_facts"]


@dataclass(frozen=True, slots=True)
class SplitBasisEvent:
    known_from: str
    ratio: float
    ratio_label: str
    supporting_periods: int


@dataclass(frozen=True, slots=True)
class ShareBasisReport:
    status: ShareBasisStatus
    events: tuple[SplitBasisEvent, ...]
    last_share_filed: str | None
    conflict_notes: tuple[str, ...]
    conflict_cutoff_filed: str | None = None


@dataclass(frozen=True, slots=True)
class _RestatementObs:
    p: int
    q: int
    old_filed: str
    new_filed: str
    new_accn: str
    period_key: tuple[str, str]
    eps_confirmed: bool


@dataclass(slots=True)
class _EventCluster:
    p: int
    q: int
    lo_filed: str
    hi_filed: str
    periods: set[tuple[str, str]]


def _parse_iso(raw: str) -> date | None:
    if not raw or len(raw) < 10:
        return None
    else:
        pass
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _is_valid_duration(start_raw: str, end_raw: str) -> bool:
    s_dt = _parse_iso(start_raw)
    e_dt = _parse_iso(end_raw)
    if s_dt is None or e_dt is None or e_dt < s_dt:
        return False
    else:
        pass
    days = (e_dt - s_dt).days + 1
    return any(lo <= days <= hi for lo, hi in _VALID_DURATION_RANGES)


def snap_clean_fraction(
    ratio: float,
    *,
    max_term: int = MAX_CLEAN_FRACTION_DENOM,
    tolerance: float = RESTATEMENT_SNAP_TOL,
) -> tuple[int, int] | None:
    """Snap a positive ratio to the simplest clean fraction `p/q` (`p != q`) within `tolerance`."""
    if not math.isfinite(ratio) or ratio <= 0.0:
        return None
    else:
        pass
    best: tuple[int, float, int, int] | None = None
    for q in range(1, max_term + 1):
        p = round(ratio * q)
        if p < 1 or p > max_term or p == q:
            continue
        else:
            pass
        if math.gcd(p, q) != 1:
            continue
        else:
            pass
        cand = p / q
        rel_err = abs(ratio / cand - 1.0)
        if rel_err <= tolerance:
            rank = (p + q, rel_err, p, q)
            if best is None or rank < best:
                best = rank
            else:
                pass
        else:
            pass
    if best is None and max_term >= MAX_CLEAN_FRACTION_DENOM:
        for p, q in _EXTENDED_CLASSIC_SPLIT_RATIOS:
            for num, den in ((p, q), (q, p)):
                cand = num / den
                rel_err = abs(ratio / cand - 1.0)
                if rel_err <= tolerance:
                    rank = (num + den, rel_err, num, den)
                    if best is None or rank < best:
                        best = rank
                    else:
                        pass
                else:
                    pass
    else:
        pass
    if best is None:
        return None
    else:
        return best[2], best[3]


def _snap_classic_split_ratio(ratio: float) -> tuple[int, int] | None:
    """Match a positive ratio against classic forward/reverse stock split ratios only."""
    if not math.isfinite(ratio) or ratio <= 0.0:
        return None
    else:
        pass
    best: tuple[float, int, int] | None = None
    for p, q in _CLASSIC_SPLIT_RATIOS:
        for num, den in ((p, q), (q, p)):
            cand = num / den
            rel_err = abs(ratio / cand - 1.0)
            if rel_err <= STEP_JUMP_SNAP_TOL:
                if best is None or rel_err < best[0]:
                    best = (rel_err, num, den)
                else:
                    pass
            else:
                pass
    if best is None:
        return None
    else:
        return best[1], best[2]


def _parse_iso_cached(raw: str, cache: dict[str, date | None]) -> date | None:
    if raw in cache:
        return cache[raw]
    else:
        parsed = _parse_iso(raw)
        cache[raw] = parsed
        return parsed


def _is_valid_duration_cached(
    start_raw: str,
    end_raw: str,
    iso_cache: dict[str, date | None],
    dur_cache: dict[tuple[str, str], bool],
) -> bool:
    key = (start_raw, end_raw)
    if key in dur_cache:
        return dur_cache[key]
    else:
        pass
    s_dt = _parse_iso_cached(start_raw, iso_cache)
    e_dt = _parse_iso_cached(end_raw, iso_cache)
    if s_dt is None or e_dt is None or e_dt < s_dt:
        ok = False
    else:
        days = (e_dt - s_dt).days + 1
        ok = any(lo <= days <= hi for lo, hi in _VALID_DURATION_RANGES)
    dur_cache[key] = ok
    return ok


def _eps_confirms_ratio(eps_old: float, eps_new: float, expected_ratio: float) -> bool:
    """True when same-sign diluted EPS restatement matches `1 / expected_ratio`.

    Allows either the standard relative tolerance (`EPS_CROSSCHECK_TOL`) OR SEC's two-decimal
    (`$0.01`) penny-rounding quantization bound `±0.0055 * (1 + 1 / expected_ratio)` on
    `|eps_old / expected_ratio - eps_new|`, preventing false split conflicts when small post-split
    EPS values round to the nearest cent (e.g. `$1.74 / 10 = $0.174 -> $0.17`).
    """
    eps_ratio = eps_old / eps_new
    if abs(eps_ratio / expected_ratio - 1.0) <= EPS_CROSSCHECK_TOL:
        return True
    else:
        pass
    penny_bound = EPS_PENNY_ROUNDING_HALF * (1.0 + 1.0 / expected_ratio)
    return abs(eps_old / expected_ratio - eps_new) <= penny_bound


def is_filing_blocked_by_conflict(
    shares_filed: str | None,
    basis: ShareBasisReport,
) -> bool:
    """True when `basis` has an unresolved conflict covering `shares_filed` (or the whole symbol).

    - Full-symbol `basis.status == "conflict"` always returns True (latest share filing itself
      conflicted or caller supplied an unrecovered conflict report).
    - When `basis.conflict_cutoff_filed` is set on a symbol whose newer filings recovered cleanly,
      only share facts with missing `shares_filed` or `shares_filed <= conflict_cutoff_filed` are
      blocked (`basis_unverified`), while strictly newer filings remain verified.
    """
    if basis.status == "conflict":
        return True
    else:
        pass
    cutoff = basis.conflict_cutoff_filed
    if cutoff is None:
        return False
    else:
        pass
    if not shares_filed or len(shares_filed) < 10:
        return True
    else:
        return shares_filed[:10] <= cutoff


def _extract_ranked_duration_index(
    facts: Sequence[object],
    rank_map: Mapping[str, int],
    expected_unit: str,
    *,
    iso_cache: dict[str, date | None] | None = None,
    dur_cache: dict[tuple[str, str], bool] | None = None,
) -> dict[tuple[str, str, str], float]:
    """Index duration facts in `rank_map` (`expected_unit`) by `(start_date, end_date, accn)`."""
    ic = iso_cache if iso_cache is not None else {}
    dc = dur_cache if dur_cache is not None else {}
    best: dict[tuple[str, str, str], tuple[int, str, float]] = {}
    for fact in facts:
        concept = getattr(fact, "concept", "")
        if concept not in rank_map:
            continue
        else:
            pass
        if getattr(fact, "unit", "") != expected_unit or getattr(fact, "form", "") not in SEC_FORMS:
            continue
        else:
            pass
        val = float(getattr(fact, "value", math.nan))
        if not math.isfinite(val):
            continue
        else:
            pass
        start = str(getattr(fact, "start_date", ""))
        end = str(getattr(fact, "end_date", ""))
        filed = str(getattr(fact, "filed", ""))[:10]
        accn = str(getattr(fact, "accn", ""))
        if not accn or not _is_valid_duration_cached(start, end, ic, dc):
            continue
        else:
            pass
        key = (start, end, accn)
        rank = rank_map[str(concept)]
        prev = best.get(key)
        if prev is None or rank < prev[0] or (rank == prev[0] and filed > prev[1]):
            best[key] = (rank, filed, val)
        else:
            pass
    return {k: v[2] for k, v in best.items()}


def _extract_eps_index(
    facts: Sequence[object],
    *,
    iso_cache: dict[str, date | None] | None = None,
    dur_cache: dict[tuple[str, str], bool] | None = None,
) -> dict[tuple[str, str, str], float]:
    """Index diluted EPS by `(start_date, end_date, accn)` for reciprocal split verification."""
    return _extract_ranked_duration_index(
        facts, _EPS_RANK_MAP, "USD/shares", iso_cache=iso_cache, dur_cache=dur_cache
    )


def _extract_ni_index(
    facts: Sequence[object],
    *,
    iso_cache: dict[str, date | None] | None = None,
    dur_cache: dict[tuple[str, str], bool] | None = None,
) -> dict[tuple[str, str, str], float]:
    """Index NetIncomeLoss by `(start_date, end_date, accn)` for NI-restatement split checks."""
    return _extract_ranked_duration_index(
        facts, _NI_RANK_MAP, "USD", iso_cache=iso_cache, dur_cache=dur_cache
    )


def infer_share_basis(
    facts: Sequence[object],
    *,
    latest_bar_date: str | None = None,
) -> ShareBasisReport:
    """Infer verified stock-split basis events strictly from ASC 260 share restatements.

    This intentionally runs across all available filings for a symbol regardless of `as_of`:
    only split ratios and `known_from` filing dates cross `as_of` to undo the retroactive
    split adjustment already present in `daily_bars.close`. No reported financial values cross.
    """
    grouped: dict[tuple[str, str, str], dict[str, tuple[str, float]]] = {}
    eps_facts: list[object] = []
    ni_facts: list[object] = []
    iso_cache: dict[str, date | None] = {}
    dur_cache: dict[tuple[str, str], bool] = {}
    last_share_filed: str | None = None

    for fact in facts:
        concept = getattr(fact, "concept", "")
        if concept in _SHARE_CONCEPT_SET:
            if getattr(fact, "unit", "") != "shares" or getattr(fact, "form", "") not in SEC_FORMS:
                continue
            else:
                pass
            val = float(getattr(fact, "value", math.nan))
            if not math.isfinite(val) or val <= 0.0:
                continue
            else:
                pass
            start = str(getattr(fact, "start_date", ""))
            end = str(getattr(fact, "end_date", ""))
            filed = str(getattr(fact, "filed", ""))[:10]
            accn = str(getattr(fact, "accn", ""))
            if (
                not accn
                or _parse_iso_cached(filed, iso_cache) is None
                or not _is_valid_duration_cached(start, end, iso_cache, dur_cache)
            ):
                continue
            else:
                pass
            if last_share_filed is None or filed > last_share_filed:
                last_share_filed = filed
            else:
                pass
            key = (str(concept), start, end)
            bucket = grouped.setdefault(key, {})
            prev_v = bucket.get(accn)
            if prev_v is None or filed > prev_v[0]:
                bucket[accn] = (filed, val)
            else:
                pass
        elif concept in _EPS_RANK_MAP:
            if getattr(fact, "unit", "") == "USD/shares" and getattr(fact, "form", "") in SEC_FORMS:
                eps_facts.append(fact)
            else:
                pass
        elif concept in _NI_RANK_MAP:
            if getattr(fact, "unit", "") == "USD" and getattr(fact, "form", "") in SEC_FORMS:
                ni_facts.append(fact)
            else:
                pass
        else:
            pass

    if not grouped:
        return ShareBasisReport(
            status="no_edgar_facts",
            events=(),
            last_share_filed=None,
            conflict_notes=(),
        )
    else:
        pass

    eps_by_period_accn: dict[tuple[str, str, str], float] | None = None
    ni_by_period_accn: dict[tuple[str, str, str], float] | None = None
    obs_by_accn: dict[str, list[_RestatementObs]] = {}
    conflict_accns: dict[str, str] = {}
    conflict_dates: list[str] = []

    for (_, start, end), versions_map in grouped.items():
        if len(versions_map) < 2:
            continue
        else:
            pass
        versions = sorted(
            ((filed, accn, val) for accn, (filed, val) in versions_map.items()),
            key=lambda item: (item[0], item[1]),
        )
        for idx in range(len(versions) - 1):
            old_filed, old_accn, old_val = versions[idx]
            new_filed, new_accn, new_val = versions[idx + 1]
            if new_filed <= old_filed or old_val <= 0.0:
                continue
            else:
                pass
            ratio = new_val / old_val
            if abs(ratio - 1.0) < RESTATEMENT_NOISE_BAND:
                continue
            else:
                pass
            snapped = snap_clean_fraction(ratio)
            if snapped is None:
                conflict_dates.append(new_filed)
                conflict_accns.setdefault(
                    new_accn,
                    f"申报 {new_filed} ({new_accn}) 股本重述比例 {ratio:.3f}x 无法匹配标准拆股分数",
                )
                continue
            else:
                pass
            if eps_by_period_accn is None:
                eps_by_period_accn = _extract_eps_index(
                    eps_facts, iso_cache=iso_cache, dur_cache=dur_cache
                )
            else:
                pass
            if ni_by_period_accn is None:
                ni_by_period_accn = _extract_ni_index(
                    ni_facts, iso_cache=iso_cache, dur_cache=dur_cache
                )
            else:
                pass
            p, q = snapped
            expected_ratio = p / q
            eps_old = eps_by_period_accn.get((start, end, old_accn))
            eps_new = eps_by_period_accn.get((start, end, new_accn))
            eps_confirmed = False
            if (
                eps_old is not None
                and eps_new is not None
                and abs(eps_old) >= EPS_MIN_ABS
                and abs(eps_new) >= EPS_MIN_ABS
            ):
                if eps_old * eps_new > 0.0:
                    ni_old = ni_by_period_accn.get((start, end, old_accn))
                    ni_new = ni_by_period_accn.get((start, end, new_accn))
                    if ni_old is not None and ni_new is not None:
                        if ni_old * ni_new <= 0.0:
                            conflict_dates.append(new_filed)
                            conflict_accns.setdefault(
                                new_accn,
                                f"申报 {new_filed} ({new_accn}) 股本重述 {p}:{q} "
                                "期间净利润符号翻转或为零",
                            )
                            continue
                        else:
                            eps_old_eval = eps_old * (ni_new / ni_old)
                            unsplit_pooling = _eps_confirms_ratio(eps_old, eps_new, 1.0)
                    else:
                        eps_old_eval = eps_old
                        unsplit_pooling = False
                    if not unsplit_pooling and _eps_confirms_ratio(
                        eps_old_eval, eps_new, expected_ratio
                    ):
                        eps_confirmed = True
                    else:
                        eps_ratio = eps_old / eps_new
                        conflict_dates.append(new_filed)
                        conflict_accns.setdefault(
                            new_accn,
                            f"申报 {new_filed} ({new_accn}) 股本重述 {p}:{q} "
                            f"与稀释 EPS 反向比例 {eps_ratio:.3f}x 不一致",
                        )
                        continue
                else:
                    conflict_dates.append(new_filed)
                    conflict_accns.setdefault(
                        new_accn,
                        f"申报 {new_filed} ({new_accn}) 股本重述 {p}:{q} 期间 EPS 符号翻转",
                    )
                    continue
            else:
                pass
            obs_by_accn.setdefault(new_accn, []).append(
                _RestatementObs(
                    p=p,
                    q=q,
                    old_filed=old_filed,
                    new_filed=new_filed,
                    new_accn=new_accn,
                    period_key=(start, end),
                    eps_confirmed=eps_confirmed,
                )
            )

    accepted_obs: list[_RestatementObs] = []
    conflict_notes: list[str] = list(conflict_accns.values())

    for accn, items in sorted(obs_by_accn.items()):
        if accn in conflict_accns:
            continue
        else:
            pass
        distinct_ratios = {(it.p, it.q) for it in items}
        if len(distinct_ratios) > 1:
            filed_day = max(it.new_filed for it in items)
            conflict_dates.append(filed_day)
            conflict_notes.append(
                f"申报 {filed_day} ({accn}) 内不同对比期的股本重述比例相互冲突，拒绝猜测拆股口径"
            )
            continue
        else:
            pass
        distinct_periods = {it.period_key for it in items}
        has_eps_confirm = any(it.eps_confirmed for it in items)
        if len(distinct_periods) >= 2 or (len(distinct_periods) == 1 and has_eps_confirm):
            accepted_obs.extend(items)
        else:
            pass

    # Cluster accepted observations by `(p, q)` using non-empty `(old_filed, new_filed]` intervals
    # so multiple subsequent filings restating different quarters for the same split collapse into
    # ONE event dated at the earliest restating filing (`known_from = min(new_filed)`).
    accepted_obs.sort(key=lambda o: (o.new_filed, o.old_filed))
    clusters: list[_EventCluster] = []
    for obs in accepted_obs:
        merged = False
        for cl in clusters:
            if cl.p == obs.p and cl.q == obs.q:
                new_lo = max(cl.lo_filed, obs.old_filed)
                new_hi = min(cl.hi_filed, obs.new_filed)
                if new_lo < new_hi:
                    cl.lo_filed = new_lo
                    cl.hi_filed = new_hi
                    cl.periods.add(obs.period_key)
                    merged = True
                    break
                else:
                    pass
            else:
                pass
        if not merged:
            clusters.append(
                _EventCluster(
                    p=obs.p,
                    q=obs.q,
                    lo_filed=obs.old_filed,
                    hi_filed=obs.new_filed,
                    periods={obs.period_key},
                )
            )
        else:
            pass

    # Deduplicate compound clusters whose interval strictly contains narrower accepted events
    # whose product of ratios already explains this cluster's ratio.
    clusters.sort(
        key=lambda cl: (
            cl.hi_filed,
            (_parse_iso(cl.hi_filed) or date.min) - (_parse_iso(cl.lo_filed) or date.min),
        )
    )
    final_clusters: list[_EventCluster] = []
    for cl in clusters:
        cl_ratio = cl.p / cl.q
        inside = [
            prev
            for prev in final_clusters
            if cl.lo_filed < prev.hi_filed <= cl.hi_filed
            and not (prev.lo_filed == cl.lo_filed and prev.hi_filed == cl.hi_filed)
        ]
        if len(inside) >= 2:
            prod = 1.0
            for prev in inside:
                prod *= prev.p / prev.q
            if abs(cl_ratio / prod - 1.0) <= RESTATEMENT_SNAP_TOL:
                continue
            else:
                pass
        else:
            pass
        final_clusters.append(cl)

    events = tuple(
        SplitBasisEvent(
            known_from=cl.hi_filed,
            ratio=round(cl.p / cl.q, 6),
            ratio_label=f"{cl.p}:{cl.q}",
            supporting_periods=len(cl.periods),
        )
        for cl in sorted(final_clusters, key=lambda c: c.hi_filed)
    )

    conflict_cutoff_filed = max(conflict_dates) if conflict_dates else None
    has_unrecovered_conflict = bool(conflict_notes) and (
        last_share_filed is None
        or conflict_cutoff_filed is None
        or conflict_cutoff_filed >= last_share_filed
    )
    if has_unrecovered_conflict:
        status: ShareBasisStatus = "conflict"
    elif (
        latest_bar_date is not None
        and last_share_filed is not None
        and latest_bar_date > last_share_filed
    ):
        status = "unverified_after_filing"
    else:
        status = "verified"

    return ShareBasisReport(
        status=status,
        events=events,
        last_share_filed=last_share_filed,
        conflict_notes=tuple(conflict_notes),
        conflict_cutoff_filed=conflict_cutoff_filed,
    )


def factor_for_filing(shares_filed: str | None, events: Sequence[SplitBasisEvent]) -> float:
    """Cumulative split-basis factor bringing a share fact filed on `shares_filed` to today."""
    if not shares_filed or not events:
        return 1.0
    else:
        pass
    factor = 1.0
    for ev in events:
        if ev.known_from > shares_filed:
            factor *= ev.ratio
        else:
            pass
    return factor


def effective_shares(row: Mapping[str, object]) -> float | None:
    """Split-adjusted diluted share count for an income quarter row (never modifies raw field)."""
    raw = row.get("weightedAverageShsOutDil")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    else:
        pass
    shares = float(raw)
    if not math.isfinite(shares) or shares <= 0.0:
        return None
    else:
        pass
    factor_raw = row.get("sharesBasisFactor", 1.0)
    if isinstance(factor_raw, bool) or not isinstance(factor_raw, (int, float)):
        factor = 1.0
    else:
        factor = float(factor_raw)
        if not math.isfinite(factor) or factor <= 0.0:
            factor = 1.0
        else:
            pass
    return shares * factor


def find_unexplained_step_jump_cutoff(
    quarters: Sequence[Mapping[str, object]],
) -> tuple[str | None, str | None]:
    """Detect unexplained consecutive-quarter share jumps matching classic split ratios.

    Walks newest-to-oldest using normalized `effective_shares`. When an adjacent quarter pair
    shows a jump matching a classic stock split ratio (e.g. 2:1, 3:2, 4:1, 10:1 or inverse),
    returns `(cutoff_period_date, reason_note)` so all quarters on/before `cutoff_period_date`
    are nulled out (`basis_unverified`) rather than silently scaled or distorted.
    """
    valid: list[tuple[str, float]] = []
    for row in quarters:
        day_raw = row.get("date")
        sh = effective_shares(row)
        if isinstance(day_raw, str) and len(day_raw) >= 10 and sh is not None:
            valid.append((day_raw[:10], sh))
        else:
            pass
    if len(valid) < 2:
        return None, None
    else:
        pass

    for idx in range(len(valid) - 2, -1, -1):
        older_day, older_sh = valid[idx]
        newer_day, newer_sh = valid[idx + 1]
        ratio = newer_sh / older_sh
        if ratio < 1.5 and ratio > 1.0 / 1.5:
            continue
        else:
            pass
        snapped = _snap_classic_split_ratio(ratio)
        if snapped is not None:
            p, q = snapped
            note = (
                f"检测到未解释的股本阶跃（{older_day} → {newer_day} 约 {p}:{q}，"
                f"比例 {ratio:.2f}x），已将 {older_day} 及之前历史区间标为 N/A（未自动猜测调整）"
            )
            return older_day, note
        else:
            pass
    return None, None
