"""Pure Cross-Sectional Factor Engine (`F1–F6`, `factor-proto-v1`, zero I/O).

Authorized numerical domain module alongside `factor_screen.py`, `quant_math.py`,
`strategy_fast.py`, and `verify_core.py`:
- Zero I/O, zero `adjclose`, zero global RNG, zero mutable module state, `BARE_IF_LIMIT = 0`.
- Strict causal & point-in-time semantics:
  - Daily bars and prices at close `t` only see bars `<= t`.
  - EDGAR PIT `financial_facts` strictly accept `form IN ('10-Q', '10-K')` (NO `/A` restatements),
    retain the **first-reported** row (minimum `(filed, accn)`) per `(concept, start_date,
    end_date, unit)`, and enforce a strict **`filed + 1 session` lag** (`fact.filed < session`).
- Missing values return `None` + explicit `missing_reason` (never `NaN`/`Inf` or zero-fill).
- Hard OOS seal: `evaluate_cs_factor_proto_v1` physically truncates panels strictly
  `< FINAL_OOS_START` (`2022-12-01`) minus `>= 21` embargo sessions.
- Tier B survivorship honesty: Tier B (active US stocks + 12 custom thematic baskets) is tagged
  `live_rank_only_survivorship_unverified` and hard-capped at `diagnostic_pass` (can NEVER
  become `promoted`).
"""

from __future__ import annotations

import hashlib
import json
import math
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

import numpy as np
from scipy import stats

from app.domain import quant_math as qm
from app.domain import share_basis as sb
from app.domain import verify_core
from app.domain.edgar_facts import FinancialFact

CS_ENGINE_VERSION = "cs-factor-v1.0"
FACTOR_PROTOCOL_V1 = "factor-proto-v1"
DEV_OOS_START = verify_core.FINAL_OOS_START
EMBARGO_SESSIONS = 21

TRADING_DAYS = 252.0
_EPS = 1e-12

FactorTier = Literal["A", "B"]
DefTier = Literal["A", "B", "AB"]
FactorVerdict = Literal["promoted", "diagnostic_pass", "fail", "insufficient_data"]
DenomBasis = Literal["total_assets", "book_capital_proxy"]
EvalSplit = Literal["dev", "forward_oos"]

TIER_A_SURVIVORSHIP_STATUS = "clean"
TIER_B_SURVIVORSHIP_STATUS = "live_rank_only_survivorship_unverified"

# 30 liquid ETFs listed on or before 2006-07 (survivorship-clean Tier A universe).
TIER_A_ETFS: tuple[str, ...] = (
    "SPY",
    "QQQ",
    "IWM",
    "DIA",
    "RSP",
    "XLB",
    "XLE",
    "XLF",
    "XLI",
    "XLK",
    "XLP",
    "XLU",
    "XLV",
    "XLY",
    "SMH",
    "IGV",
    "XBI",
    "ITA",
    "KRE",
    "TLT",
    "IEF",
    "SHY",
    "LQD",
    "TIP",
    "GLD",
    "SLV",
    "USO",
    "DBC",
    "EFA",
    "EEM",
)

TIER_A_SECTOR_GROUPS: dict[str, str] = {
    "SPY": "equity_index",
    "QQQ": "equity_index",
    "IWM": "equity_index",
    "DIA": "equity_index",
    "RSP": "equity_index",
    "XLB": "equity_sector",
    "XLE": "equity_sector",
    "XLF": "equity_sector",
    "XLI": "equity_sector",
    "XLK": "equity_sector",
    "XLP": "equity_sector",
    "XLU": "equity_sector",
    "XLV": "equity_sector",
    "XLY": "equity_sector",
    "SMH": "equity_sector",
    "IGV": "equity_sector",
    "XBI": "equity_sector",
    "ITA": "equity_sector",
    "KRE": "equity_sector",
    "TLT": "fixed_income",
    "IEF": "fixed_income",
    "SHY": "fixed_income",
    "LQD": "fixed_income",
    "TIP": "fixed_income",
    "GLD": "commodities",
    "SLV": "commodities",
    "USO": "commodities",
    "DBC": "commodities",
    "EFA": "intl_equity",
    "EEM": "intl_equity",
}

# EDGAR concept priority chains (strictly matching `financial_facts` concepts; no edits to
# `edgar_facts.py` required).
PIT_FORMS: frozenset[str] = frozenset({"10-Q", "10-K"})
ASSETS_CONCEPTS: tuple[str, ...] = ("Assets",)
REVENUE_CONCEPTS: tuple[str, ...] = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "Revenues",
    "SalesRevenueNet",
    "SalesRevenueGoodsNet",
    "SalesRevenueServicesNet",
    "TotalRevenuesAndOtherIncome",
    "RevenuesNetOfInterestExpense",
    "InsuranceServicesRevenue",
)
COST_CONCEPTS: tuple[str, ...] = (
    "CostOfGoodsAndServicesSold",
    "CostOfRevenue",
    "CostOfGoodsSold",
    "CostOfServices",
)
GROSS_PROFIT_CONCEPTS: tuple[str, ...] = ("GrossProfit",)
OCF_CONCEPTS: tuple[str, ...] = (
    "NetCashProvidedByUsedInOperatingActivities",
    "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
)
CAPEX_CONCEPTS: tuple[str, ...] = (
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
    "PaymentsToAcquirePropertyPlantAndEquipmentAndIntangibleAssets",
    "PaymentsForCapitalImprovements",
)
NI_CONCEPTS: tuple[str, ...] = (
    "NetIncomeLoss",
    "NetIncomeLossAvailableToCommonStockholdersBasic",
    "ProfitLoss",
)
EPS_CONCEPTS: tuple[str, ...] = (
    "EarningsPerShareDiluted",
    "EarningsPerShareBasicAndDiluted",
    "EarningsPerShareBasic",
)
COVER_SHARES_CONCEPT = "EntityCommonStockSharesOutstanding"
DILUTED_SHARES_CONCEPTS: tuple[str, ...] = (
    "WeightedAverageNumberOfDilutedSharesOutstanding",
    "WeightedAverageNumberOfShareOutstandingBasicAndDiluted",
    "WeightedAverageNumberOfSharesOutstandingBasic",
)
SBC_CONCEPTS: tuple[str, ...] = (
    "ShareBasedCompensation",
    "AllocatedShareBasedCompensationExpense",
)
EQUITY_CONCEPTS: tuple[str, ...] = (
    "StockholdersEquity",
    "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
)
LT_DEBT_NC_CONCEPTS: tuple[str, ...] = ("LongTermDebtNoncurrent",)
LT_DEBT_TOT_CONCEPTS: tuple[str, ...] = (
    "LongTermDebt",
    "LongTermDebtAndCapitalLeaseObligations",
)
DEBT_CURRENT_CONCEPTS: tuple[str, ...] = ("DebtCurrent",)
LT_DEBT_CURRENT_CONCEPTS: tuple[str, ...] = ("LongTermDebtCurrent",)
ST_ONLY_DEBT_CONCEPTS: tuple[str, ...] = ("ShortTermBorrowings", "CommercialPaper")
TOT_DEBT_FALLBACK_CONCEPTS: tuple[str, ...] = ("DebtAndCapitalLeaseObligations",)

ALL_CS_EDGAR_CONCEPTS: frozenset[str] = frozenset(
    {
        *ASSETS_CONCEPTS,
        *REVENUE_CONCEPTS,
        *COST_CONCEPTS,
        *GROSS_PROFIT_CONCEPTS,
        *OCF_CONCEPTS,
        *CAPEX_CONCEPTS,
        *NI_CONCEPTS,
        *EPS_CONCEPTS,
        COVER_SHARES_CONCEPT,
        *DILUTED_SHARES_CONCEPTS,
        *SBC_CONCEPTS,
        *EQUITY_CONCEPTS,
        *LT_DEBT_NC_CONCEPTS,
        *LT_DEBT_TOT_CONCEPTS,
        *DEBT_CURRENT_CONCEPTS,
        *LT_DEBT_CURRENT_CONCEPTS,
        *ST_ONLY_DEBT_CONCEPTS,
        *TOT_DEBT_FALLBACK_CONCEPTS,
    }
)

FACTOR_IDS_TIER_A: tuple[str, ...] = ("F1_MOM", "F2_LOW_RISK")
FACTOR_IDS_TIER_B: tuple[str, ...] = (
    "F1_MOM",
    "F2_LOW_RISK",
    "F3_VALUE",
    "F4_QUALITY",
    "F5_FUND_MOM",
    "F6_ISSUANCE",
)
COMPOSITE_ID = "COMPOSITE"

FACTOR_ALIASES: dict[str, str] = {
    "COMPOSITE": "COMPOSITE",
    "F1": "F1_MOM",
    "F1_MOM": "F1_MOM",
    "MOM": "F1_MOM",
    "F2": "F2_LOW_RISK",
    "F2_LOW_RISK": "F2_LOW_RISK",
    "LOW_RISK": "F2_LOW_RISK",
    "F3": "F3_VALUE",
    "F3_VALUE": "F3_VALUE",
    "VALUE": "F3_VALUE",
    "F4": "F4_QUALITY",
    "F4_QUALITY": "F4_QUALITY",
    "QUALITY": "F4_QUALITY",
    "F5": "F5_FUND_MOM",
    "F5_FUND_MOM": "F5_FUND_MOM",
    "FUND_MOM": "F5_FUND_MOM",
    "F6": "F6_ISSUANCE",
    "F6_ISSUANCE": "F6_ISSUANCE",
    "ISSUANCE": "F6_ISSUANCE",
}

TIER_A_REBALANCE_STEP = 5
TIER_B_REBALANCE_STEP = 21
TIER_A_ONE_WAY_COST_BPS = 10.0
TIER_B_ONE_WAY_COST_BPS = 25.0
TIER_A_MIN_MEDIAN_N = 20.0
TIER_B_MIN_MEDIAN_N = 200.0
TIER_A_MIN_IC = 0.03
TIER_B_MIN_IC = 0.02
PROTO_MIN_N_DATES = 120
PROTO_MIN_IC_IR = 0.50
PROTO_MIN_IC_HAC_T_CANONICAL = 2.5
PROTO_MIN_IC_HAC_T_AST = 3.0
PROTO_MIN_MONO_RHO = 0.90
PROTO_MIN_ROLLING_3Y_POS_FRAC = 0.60
PROTO_MIN_QSPREAD_HAC_T = 2.0
PROTO_MIN_SUBPERIOD_POS = 2
PROTO_MAX_CORR = 0.70
PROTO_MIN_MARGINAL_IC_T = 2.0
ASSETS_COVERAGE_SWITCH = 0.80


@dataclass(frozen=True, slots=True)
class CsFactorDef:
    id: str
    family: str
    tier: DefTier
    version: str
    preregistered_at: str
    spec: dict[str, Any]

    @property
    def spec_json(self) -> str:
        return json.dumps(self.spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @property
    def sha256(self) -> str:
        payload = {
            "id": self.id,
            "family": self.family,
            "tier": self.tier,
            "version": self.version,
            "preregistered_at": self.preregistered_at,
            "spec": self.spec,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


CANONICAL_FACTOR_DEFS: tuple[CsFactorDef, ...] = (
    CsFactorDef(
        id="F1_MOM",
        family="momentum",
        tier="AB",
        version="v1",
        preregistered_at="2026-12-30",
        spec={
            "code": "F1",
            "formula": "((P[t-21]/P[t-252])-1) / sigma63[t]",
            "legs": ["mom_12_1_vol_scaled"],
            "weights": "equal_weight_sector_neutral_z",
            "direction": "higher_is_bullish",
        },
    ),
    CsFactorDef(
        id="F2_LOW_RISK",
        family="low_risk",
        tier="AB",
        version="v1",
        preregistered_at="2026-12-30",
        spec={
            "code": "F2",
            "formula": "0.5*z(-sigma252) + 0.5*z(-maxDD252)",
            "legs": ["neg_sigma252", "neg_max_dd252"],
            "weights": "equal_weight_sector_neutral_z",
            "direction": "higher_is_lower_risk",
        },
    ),
    CsFactorDef(
        id="F3_VALUE",
        family="value",
        tier="B",
        version="v1",
        preregistered_at="2026-12-30",
        spec={
            "code": "F3",
            "formula": "0.5*z((OCF_ttm-Capex_ttm)/mcap) + 0.5*z(EPS_ttm/close)",
            "legs": ["fcf_yield", "earnings_yield"],
            "pit_lag": "filed + 1 session (10-Q/10-K first-reported, no /A)",
            "weights": "equal_weight_sector_neutral_z",
            "direction": "higher_is_cheaper",
        },
    ),
    CsFactorDef(
        id="F4_QUALITY",
        family="quality",
        tier="B",
        version="v1",
        preregistered_at="2026-12-30",
        spec={
            "code": "F4",
            "formula": "0.5*z(+GP_ttm/denom) + 0.5*z(-(NI_ttm-OCF_ttm)/denom)",
            "legs": ["gp_over_denom", "neg_accruals_over_denom"],
            "denom_rule": (
                "total_assets if us-gaap:Assets covers >=80% of panel on date, "
                "else book_capital_proxy = StockholdersEquity + coalesce(total_debt, 0)"
            ),
            "gp_fallback": "GrossProfit else (Revenue_ttm - CostOfRevenue_ttm)",
            "pit_lag": "filed + 1 session (10-Q/10-K first-reported, no /A)",
            "weights": "equal_weight_sector_neutral_z",
            "direction": "higher_is_higher_quality",
        },
    ),
    CsFactorDef(
        id="F5_FUND_MOM",
        family="fundamental_momentum",
        tier="B",
        version="v1",
        preregistered_at="2026-12-30",
        spec={
            "code": "F5",
            "formula": "0.5*z(rev_ttm_yoy_accel) + 0.5*z(eps_seasonal_rw_sue)",
            "legs": ["rev_ttm_yoy_accel", "eps_sue"],
            "revisions_included": False,
            "pit_lag": "filed + 1 session (10-Q/10-K first-reported, no /A)",
            "weights": "equal_weight_sector_neutral_z",
            "direction": "higher_is_stronger_fundamental_momentum",
        },
    ),
    CsFactorDef(
        id="F6_ISSUANCE",
        family="issuance",
        tier="B",
        version="v1",
        preregistered_at="2026-12-30",
        spec={
            "code": "F6",
            "formula": "0.5*z(-delta_shares_12m) + 0.5*z(-SBC_ttm/Rev_ttm)",
            "legs": ["neg_delta_shares_12m", "neg_sbc_to_rev"],
            "pit_lag": "filed + 1 session (10-Q/10-K first-reported, no /A)",
            "weights": "equal_weight_sector_neutral_z",
            "direction": "higher_is_lower_dilution",
        },
    ),
)

CANONICAL_FACTOR_MAP: dict[str, CsFactorDef] = {d.id: d for d in CANONICAL_FACTOR_DEFS}


@dataclass(frozen=True, slots=True)
class CsScoreRow:
    as_of: str
    tier: FactorTier
    symbol: str
    factor_id: str
    raw: float | None
    z_sector_neutral: float | None
    rank_pct: float | None
    decile: int | None


@dataclass(frozen=True, slots=True)
class CsFactorEvalResult:
    factor_id: str
    protocol: str
    split: EvalSplit
    tier: FactorTier
    n_dates: int
    median_n: float | None
    ic_mean: float | None
    ic_ir: float | None
    ic_hac_t: float | None
    mono_rho: float | None
    qspread_net_ann: float | None
    qspread_hac_t: float | None
    turnover: float | None
    decay63: float | None
    max_corr: float | None
    marginal_ic_t: float | None
    rolling_3y_pos_frac: float | None
    subperiod_pos_count: int
    verdict: FactorVerdict
    fail_reasons: tuple[str, ...]
    checks: dict[str, bool]
    data_sha: str
    denom_basis: DenomBasis | None = None
    missing_reason: str | None = None
    survivorship_status: str = TIER_A_SURVIVORSHIP_STATUS

    def to_dict(self) -> dict[str, Any]:
        return {
            "factor_id": self.factor_id,
            "protocol": self.protocol,
            "split": self.split,
            "tier": self.tier,
            "survivorship_status": self.survivorship_status,
            "promotable": self.tier == "A",
            "n_dates": self.n_dates,
            "median_n": _finite(self.median_n),
            "ic_mean": _finite(self.ic_mean),
            "ic_ir": _finite(self.ic_ir),
            "ic_hac_t": _finite(self.ic_hac_t),
            "mono_rho": _finite(self.mono_rho),
            "qspread_net_ann": _finite(self.qspread_net_ann),
            "qspread_hac_t": _finite(self.qspread_hac_t),
            "turnover": _finite(self.turnover),
            "decay63": _finite(self.decay63),
            "max_corr": _finite(self.max_corr),
            "marginal_ic_t": _finite(self.marginal_ic_t),
            "rolling_3y_pos_frac": _finite(self.rolling_3y_pos_frac),
            "subperiod_pos_count": self.subperiod_pos_count,
            "verdict": self.verdict,
            "fail_reasons": list(self.fail_reasons),
            "checks": dict(self.checks),
            "data_sha": self.data_sha,
            "denom_basis": self.denom_basis,
            "missing_reason": self.missing_reason,
        }


@dataclass(frozen=True, slots=True)
class PitFundamentalSnapshot:
    as_of: str
    revenue_ttm: float | None
    cost_ttm: float | None
    gross_profit_ttm: float | None
    ocf_ttm: float | None
    capex_ttm: float | None
    ni_ttm: float | None
    eps_ttm: float | None
    sbc_ttm: float | None
    shares: float | None
    shares_4q_ago: float | None
    assets: float | None
    equity: float | None
    total_debt: float | None
    rev_yoy_accel: float | None
    eps_sue: float | None


@dataclass(frozen=True, slots=True)
class _DurationRow:
    start: date
    end: date
    days: int
    value: float
    filed: str
    accn: str
    form: str


@dataclass(frozen=True, slots=True)
class _InstantRow:
    end: date
    value: float
    filed: str
    accn: str
    form: str


def _finite(val: float | int | np.floating[Any] | None) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    else:
        fval = float(val)
        return fval if math.isfinite(fval) else None


def normalize_factor_id(raw: str) -> str:
    """Normalize short aliases (`F1`..`F6`, `composite`) to canonical IDs."""
    cleaned = raw.strip().upper()
    if cleaned in FACTOR_ALIASES:
        return FACTOR_ALIASES[cleaned]
    else:
        raise ValueError(f"unknown factor identifier: {raw!r}")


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


def _duration_kind(days: int) -> str | None:
    if 60 <= days <= 115:
        return "Q"
    elif 165 <= days <= 200:
        return "6M"
    elif 255 <= days <= 290:
        return "9M"
    elif 345 <= days <= 385:
        return "FY"
    else:
        return None


def _has_near_end(target: date, candidates: Sequence[date], tol: int = 5) -> date | None:
    for d in candidates:
        if abs((d - target).days) <= tol:
            return d
        else:
            pass
    return None


# ---------------------------------------------------------------------------
# Strict First-Reported EDGAR PIT Resolver (`10-Q`/`10-K` ONLY, `filed + 1 session`)
# ---------------------------------------------------------------------------


def filter_first_reported_facts(
    facts: Sequence[FinancialFact],
    *,
    as_of: str | None = None,
) -> list[FinancialFact]:
    """Keep strictly first-reported `10-Q`/`10-K` facts (NO `/A`), lag `filed < as_of`."""
    best: dict[tuple[str, str, str, str], FinancialFact] = {}
    cutoff = as_of[:10] if as_of is not None else None
    for fact in facts:
        if fact.form not in PIT_FORMS:
            continue
        else:
            pass
        if fact.concept not in ALL_CS_EDGAR_CONCEPTS:
            continue
        else:
            pass
        if not fact.filed or len(fact.filed) < 10:
            continue
        else:
            pass
        filed_day = fact.filed[:10]
        # Strict `filed + 1 session` lag: on session `as_of`, only filings with `filed < as_of`.
        if cutoff is not None and filed_day >= cutoff:
            continue
        else:
            pass
        if not math.isfinite(fact.value):
            continue
        else:
            pass
        key = (fact.concept, fact.start_date, fact.end_date, fact.unit)
        prev = best.get(key)
        if prev is None or (filed_day, fact.accn) < (prev.filed[:10], prev.accn):
            best[key] = fact
        else:
            pass
    return list(best.values())


def _find_multi_class_cover_bad(facts: Sequence[FinancialFact]) -> frozenset[tuple[date, str]]:
    """Reject cover-page share buckets `(end_date, accn)` with >1 distinct reported value."""
    buckets: dict[tuple[date, str], list[float]] = {}
    for f in facts:
        if (
            f.form not in PIT_FORMS
            or f.concept != COVER_SHARES_CONCEPT
            or f.unit != "shares"
            or f.start_date
            or not f.accn
            or not math.isfinite(f.value)
        ):
            continue
        else:
            pass
        e_dt = _parse_iso(f.end_date)
        if e_dt is None:
            continue
        else:
            pass
        buckets.setdefault((e_dt, f.accn), []).append(float(f.value))
    bad: set[tuple[date, str]] = set()
    for key, vals in buckets.items():
        if len(vals) < 2:
            continue
        else:
            pass
        ref = vals[0]
        tol = 1e-6 * max(1.0, abs(ref))
        if any(abs(v - ref) > tol for v in vals[1:]):
            bad.add(key)
        else:
            pass
    return frozenset(bad)


def _group_first_reported_by_concept(
    first_facts: Sequence[FinancialFact],
    *,
    split_events: Sequence[sb.SplitBasisEvent] = (),
    pit_basis: sb.ShareBasisReport | None = None,
    bad_cover_buckets: frozenset[tuple[date, str]] = frozenset(),
) -> tuple[
    dict[tuple[str, str], list[_DurationRow]],
    dict[tuple[str, str], list[_InstantRow]],
]:
    dur_map: dict[tuple[str, str], list[_DurationRow]] = {}
    inst_map: dict[tuple[str, str], list[_InstantRow]] = {}
    full_conflict = pit_basis is not None and pit_basis.status == "conflict"
    share_or_eps = (
        frozenset(DILUTED_SHARES_CONCEPTS) | frozenset(EPS_CONCEPTS) | {COVER_SHARES_CONCEPT}
    )

    for f in first_facts:
        e_dt = _parse_iso(f.end_date)
        if e_dt is None:
            continue
        else:
            pass
        filed_day = f.filed[:10]
        adj_val = float(f.value)
        if f.concept in share_or_eps:
            if full_conflict:
                continue
            else:
                pass
            if pit_basis is not None and sb.is_filing_blocked_by_conflict(filed_day, pit_basis):
                continue
            else:
                pass
            if f.concept == COVER_SHARES_CONCEPT and (e_dt, f.accn) in bad_cover_buckets:
                continue
            else:
                pass
            factor = sb.factor_for_filing(filed_day, split_events)
            if factor <= 0.0 or not math.isfinite(factor):
                continue
            else:
                pass
            adj_val = adj_val / factor if f.concept in EPS_CONCEPTS else adj_val * factor
        else:
            pass

        cu = (f.concept, f.unit)
        if not f.start_date:
            inst_map.setdefault(cu, []).append(
                _InstantRow(end=e_dt, value=adj_val, filed=filed_day, accn=f.accn, form=f.form)
            )
        else:
            s_dt = _parse_iso(f.start_date)
            if s_dt is None or e_dt < s_dt:
                continue
            else:
                pass
            days = _inclusive_days(s_dt, e_dt)
            if _duration_kind(days) is None:
                continue
            else:
                pass
            dur_map.setdefault(cu, []).append(
                _DurationRow(
                    start=s_dt,
                    end=e_dt,
                    days=days,
                    value=adj_val,
                    filed=filed_day,
                    accn=f.accn,
                    form=f.form,
                )
            )
    return dur_map, inst_map


def _select_duration_dict(
    dur_map: Mapping[tuple[str, str], Sequence[_DurationRow]],
    concepts: Sequence[str],
    unit: str,
) -> dict[tuple[date, date], _DurationRow]:
    best: dict[tuple[date, date], _DurationRow] = {}
    for concept in concepts:
        rows = dur_map.get((concept, unit))
        if not rows:
            continue
        else:
            pass
        for row in rows:
            k = (row.start, row.end)
            if k not in best:
                best[k] = row
            else:
                pass
    return best


def _select_latest_instant(
    inst_map: Mapping[tuple[str, str], Sequence[_InstantRow]],
    concepts: Sequence[str],
    unit: str,
    as_of_dt: date,
    *,
    max_age_days: int = 420,
) -> tuple[date, float] | None:
    best: tuple[date, float] | None = None
    for concept in concepts:
        rows = inst_map.get((concept, unit))
        if not rows:
            continue
        else:
            pass
        for row in rows:
            if row.end > as_of_dt or (as_of_dt - row.end).days > max_age_days:
                continue
            else:
                pass
            if best is None or row.end > best[0]:
                best = (row.end, row.value)
            else:
                pass
        if best is not None:
            return best
        else:
            pass
    return best


def _build_quarterly_series(
    dur_dict: Mapping[tuple[date, date], _DurationRow],
) -> list[tuple[date, float]]:
    """Derive standalone quarterly flows from first-reported Q/6M/9M/FY intervals."""
    by_q: dict[date, float] = {}
    six_m: dict[date, list[_DurationRow]] = {}
    nine_m: dict[date, list[_DurationRow]] = {}
    fy_rows: list[_DurationRow] = []

    for row in dur_dict.values():
        kind = _duration_kind(row.days)
        if kind == "Q":
            if row.end not in by_q:
                by_q[row.end] = row.value
            else:
                pass
        elif kind == "6M":
            six_m.setdefault(row.start, []).append(row)
        elif kind == "9M":
            nine_m.setdefault(row.start, []).append(row)
        elif kind == "FY":
            fy_rows.append(row)
        else:
            pass

    q_by_start: dict[date, list[_DurationRow]] = {}
    for row in dur_dict.values():
        if _duration_kind(row.days) == "Q":
            q_by_start.setdefault(row.start, []).append(row)
        else:
            pass

    # Q2 = 6M - Q1
    for s_dt, rows6 in six_m.items():
        q1_list = q_by_start.get(s_dt, ())
        q1_ends = [r.end for r in q1_list]
        for r6 in rows6:
            if _has_near_end(r6.end, list(by_q.keys())) is not None:
                continue
            else:
                pass
            q1_match = next(
                (r for r in q1_list if 75 <= (r6.end - r.end).days <= 110),
                None,
            )
            if q1_match is not None and q1_ends:
                by_q[r6.end] = r6.value - q1_match.value
            else:
                pass

    # Q3 = 9M - 6M
    for s_dt, rows9 in nine_m.items():
        r6_list = six_m.get(s_dt, ())
        for r9 in rows9:
            if _has_near_end(r9.end, list(by_q.keys())) is not None:
                continue
            else:
                pass
            r6_match = next(
                (r for r in r6_list if 75 <= (r9.end - r.end).days <= 110),
                None,
            )
            if r6_match is not None:
                by_q[r9.end] = r9.value - r6_match.value
            else:
                pass

    # Q4 = FY - 9M (fallback: FY - sum of 3 standalone Qs inside FY)
    for rfy in fy_rows:
        if _has_near_end(rfy.end, list(by_q.keys())) is not None:
            continue
        else:
            pass
        r9_list = nine_m.get(rfy.start, ())
        r9_match = next(
            (r for r in r9_list if 75 <= (rfy.end - r.end).days <= 110),
            None,
        )
        if r9_match is not None:
            by_q[rfy.end] = rfy.value - r9_match.value
        else:
            in_fy = [
                (e_dt, val)
                for e_dt, val in sorted(by_q.items())
                if rfy.start <= e_dt < rfy.end and (rfy.end - e_dt).days >= 65
            ]
            if len(in_fy) == 3:
                by_q[rfy.end] = rfy.value - (in_fy[0][1] + in_fy[1][1] + in_fy[2][1])
            else:
                pass

    return sorted(by_q.items(), key=lambda item: item[0])


def _build_shares_quarterly_series(
    shares_dur: Mapping[tuple[date, date], _DurationRow],
) -> list[tuple[date, float]]:
    """Standalone quarterly weighted-average shares (NEVER subtract FY - sum(Q1..Q3)!)."""
    by_q: dict[date, float] = {}
    fy_rows: list[_DurationRow] = []
    for row in shares_dur.values():
        kind = _duration_kind(row.days)
        if kind == "Q":
            if row.end not in by_q and row.value > 0.0:
                by_q[row.end] = row.value
            else:
                pass
        elif kind == "FY":
            fy_rows.append(row)
        else:
            pass
    for rfy in fy_rows:
        if _has_near_end(rfy.end, list(by_q.keys())) is not None:
            continue
        else:
            pass
        if rfy.value > 0.0:
            by_q[rfy.end] = rfy.value
        else:
            pass
    return sorted(by_q.items(), key=lambda item: item[0])


def _build_eps_quarterly_series(
    eps_dur: Mapping[tuple[date, date], _DurationRow],
    ni_q: Sequence[tuple[date, float]],
    dil_shares_q: Sequence[tuple[date, float]],
) -> list[tuple[date, float]]:
    """Standalone quarterly EPS (split-adjusted); derives Q4 strictly as `Q4_NI / Q4_shares`.

    NEVER subtracts cumulative `EPS_FY - EPS_9M` (cf. `edgar_facts.py:18`).
    """
    by_q: dict[date, float] = {}
    fy_ends: list[date] = []
    for row in eps_dur.values():
        kind = _duration_kind(row.days)
        if kind == "Q":
            if row.end not in by_q:
                by_q[row.end] = row.value
            else:
                pass
        elif kind == "FY":
            fy_ends.append(row.end)
        else:
            pass

    ni_ends = [d for d, _ in ni_q]
    ni_map = dict(ni_q)
    sh_ends = [d for d, _ in dil_shares_q]
    sh_map = dict(dil_shares_q)
    for fy_end in fy_ends:
        if _has_near_end(fy_end, list(by_q.keys())) is not None:
            continue
        else:
            pass
        ni_match_d = _has_near_end(fy_end, ni_ends)
        sh_match_d = _has_near_end(fy_end, sh_ends)
        if ni_match_d is not None and sh_match_d is not None:
            sh_val = sh_map[sh_match_d]
            if math.isfinite(sh_val) and sh_val > _EPS:
                derived = ni_map[ni_match_d] / sh_val
                if math.isfinite(derived):
                    by_q[fy_end] = float(derived)
                else:
                    pass
            else:
                pass
        else:
            pass
    return sorted(by_q.items(), key=lambda item: item[0])


def _ttm_value(
    quarters: Sequence[tuple[date, float]],
    dur_dict: Mapping[tuple[date, date], _DurationRow],
    as_of_dt: date,
    *,
    max_stale_days: int = 210,
) -> tuple[date, float] | None:
    """Compute latest valid TTM from 4 consecutive standalone quarters (or fresh FY fallback)."""
    fresh_q = [(d, v) for d, v in quarters if d <= as_of_dt]
    if len(fresh_q) >= 4:
        tail4 = fresh_q[-4:]
        gaps_ok = all(65 <= (tail4[i][0] - tail4[i - 1][0]).days <= 120 for i in range(1, 4))
        age = (as_of_dt - tail4[-1][0]).days
        if gaps_ok and age <= max_stale_days:
            return tail4[-1][0], float(tail4[0][1] + tail4[1][1] + tail4[2][1] + tail4[3][1])
        else:
            pass
    else:
        pass

    fy_cands = [
        (r.end, r.value)
        for r in dur_dict.values()
        if _duration_kind(r.days) == "FY" and r.end <= as_of_dt and (as_of_dt - r.end).days <= 420
    ]
    if fy_cands:
        fy_cands.sort(key=lambda item: item[0])
        return fy_cands[-1]
    else:
        return None


def _ttm_window_history(
    quarters: Sequence[tuple[date, float]],
    as_of_dt: date,
) -> list[tuple[date, float]]:
    """Build rolling 4Q-sum TTM history strictly ending `<= as_of_dt`."""
    fresh_q = [(d, v) for d, v in quarters if d <= as_of_dt]
    out: list[tuple[date, float]] = []
    if len(fresh_q) < 4:
        return out
    else:
        pass
    for idx in range(3, len(fresh_q)):
        chunk = fresh_q[idx - 3 : idx + 1]
        if all(65 <= (chunk[j][0] - chunk[j - 1][0]).days <= 120 for j in range(1, 4)):
            out.append((chunk[-1][0], float(chunk[0][1] + chunk[1][1] + chunk[2][1] + chunk[3][1])))
        else:
            pass
    return out


def _compute_rev_yoy_accel(
    rev_q: Sequence[tuple[date, float]],
    as_of_dt: date,
    *,
    max_stale_days: int = 210,
) -> float | None:
    """TTM revenue YoY acceleration: `YoY_now - YoY_prev_year` (strictly causal)."""
    ttms = _ttm_window_history(rev_q, as_of_dt)
    if len(ttms) < 9:
        return None
    else:
        pass
    end_now, ttm_now = ttms[-1]
    if (as_of_dt - end_now).days > max_stale_days:
        return None
    else:
        pass
    end_4, ttm_4 = ttms[-5]
    end_8, ttm_8 = ttms[-9]
    if not (330 <= (end_now - end_4).days <= 400 and 330 <= (end_4 - end_8).days <= 400):
        return None
    else:
        pass
    if ttm_4 <= _EPS or ttm_8 <= _EPS:
        return None
    else:
        pass
    yoy_now = (ttm_now / ttm_4) - 1.0
    yoy_prev = (ttm_4 / ttm_8) - 1.0
    return _finite(yoy_now - yoy_prev)


def _compute_eps_sue(
    eps_q: Sequence[tuple[date, float]],
    as_of_dt: date,
    *,
    max_stale_days: int = 210,
) -> float | None:
    """Seasonal random-walk EPS SUE: `(EPS_q0 - EPS_q-4) / std(seasonal diffs, 4..8 prior q)`."""
    fresh = [(d, v) for d, v in eps_q if d <= as_of_dt]
    if len(fresh) < 8:
        return None
    else:
        pass
    end_now = fresh[-1][0]
    if (as_of_dt - end_now).days > max_stale_days:
        return None
    else:
        pass
    diffs: list[float] = []
    # Walk backwards collecting matched year-ago quarters (`330..400d` gap).
    for i in range(len(fresh) - 1, 3, -1):
        d_cur, v_cur = fresh[i]
        match = next(
            (v_p for d_p, v_p in reversed(fresh[:i]) if 330 <= (d_cur - d_p).days <= 400),
            None,
        )
        if match is not None:
            diffs.append(float(v_cur - match))
        else:
            pass
        if len(diffs) >= 9:
            break
        else:
            pass
    if len(diffs) < 5:
        return None
    else:
        pass
    cur_diff = diffs[0]
    prior_diffs = np.asarray(diffs[1:9], dtype=np.float64)
    sd = float(np.std(prior_diffs, ddof=1))
    if not math.isfinite(sd) or sd <= 1e-8:
        return None
    else:
        return _finite(cur_diff / sd)


def _compute_total_debt_at(
    inst_map: Mapping[tuple[str, str], Sequence[_InstantRow]],
    as_of_dt: date,
) -> float | None:
    lt_nc = _select_latest_instant(inst_map, LT_DEBT_NC_CONCEPTS, "USD", as_of_dt)
    lt_tot = _select_latest_instant(inst_map, LT_DEBT_TOT_CONCEPTS, "USD", as_of_dt)
    debt_cur = _select_latest_instant(inst_map, DEBT_CURRENT_CONCEPTS, "USD", as_of_dt)
    lt_cur = _select_latest_instant(inst_map, LT_DEBT_CURRENT_CONCEPTS, "USD", as_of_dt)
    st_only = _select_latest_instant(inst_map, ST_ONLY_DEBT_CONCEPTS, "USD", as_of_dt)
    tot_fb = _select_latest_instant(inst_map, TOT_DEBT_FALLBACK_CONCEPTS, "USD", as_of_dt)

    if debt_cur is not None:
        cur_val: float | None = debt_cur[1]
    elif lt_cur is not None and st_only is not None:
        cur_val = lt_cur[1] + st_only[1]
    elif lt_cur is not None:
        cur_val = lt_cur[1]
    elif st_only is not None:
        cur_val = st_only[1]
    else:
        cur_val = None

    if lt_nc is not None:
        return _finite(lt_nc[1] + (cur_val if cur_val is not None else 0.0))
    elif lt_tot is not None:
        return _finite(lt_tot[1] + (st_only[1] if st_only is not None and st_only[1] > 0 else 0.0))
    elif tot_fb is not None:
        return _finite(tot_fb[1])
    elif cur_val is not None:
        return _finite(cur_val)
    else:
        return None


def _select_shares_pair_with_dates(
    inst_map: Mapping[tuple[str, str], Sequence[_InstantRow]],
    dur_dict_shares: Mapping[tuple[date, date], _DurationRow],
    as_of_dt: date,
) -> tuple[float | None, float | None, list[tuple[date, int]]]:
    """Return `(shares_now, shares_4q_ago, expiry_sources)` in split-adjusted units."""
    expiries: list[tuple[date, int]] = []
    cover_rows = [
        (r.end, r.value)
        for r in inst_map.get((COVER_SHARES_CONCEPT, "shares"), ())
        if r.end <= as_of_dt and r.value > 0.0
    ]
    cover_by_end: dict[date, float] = {}
    for d, v in cover_rows:
        if d not in cover_by_end:
            cover_by_end[d] = v
        else:
            pass
    cover_sorted = sorted(cover_by_end.items(), key=lambda x: x[0])

    if cover_sorted and (as_of_dt - cover_sorted[-1][0]).days <= 240:
        d_now, s_now = cover_sorted[-1]
        expiries.append((d_now, 240))
        s_prev = next(
            (v for d, v in reversed(cover_sorted[:-1]) if 330 <= (d_now - d).days <= 400),
            None,
        )
        if s_prev is not None:
            return _finite(s_now), _finite(s_prev), expiries
        else:
            shares_now_cover: float | None = _finite(s_now)
    else:
        shares_now_cover = None

    q_shares = [
        (d, v)
        for d, v in _build_shares_quarterly_series(dur_dict_shares)
        if d <= as_of_dt and v > 0.0
    ]
    if q_shares and (as_of_dt - q_shares[-1][0]).days <= 240:
        d_now_q, s_now_q = q_shares[-1]
        expiries.append((d_now_q, 240))
        s_prev_q = next(
            (v for d, v in reversed(q_shares[:-1]) if 330 <= (d_now_q - d).days <= 400),
            None,
        )
        eff_now = shares_now_cover if shares_now_cover is not None else _finite(s_now_q)
        return eff_now, _finite(s_prev_q), expiries
    else:
        return shares_now_cover, None, expiries


def _select_shares_pair(
    inst_map: Mapping[tuple[str, str], Sequence[_InstantRow]],
    dur_dict_shares: Mapping[tuple[date, date], _DurationRow],
    as_of_dt: date,
) -> tuple[float | None, float | None]:
    s_now, s_prev, _ = _select_shares_pair_with_dates(inst_map, dur_dict_shares, as_of_dt)
    return s_now, s_prev


def _compute_matched_gp_ttm_with_date(
    gp_q: Sequence[tuple[date, float]],
    gp_dur: Mapping[tuple[date, date], _DurationRow],
    rev_q: Sequence[tuple[date, float]],
    rev_dur: Mapping[tuple[date, date], _DurationRow],
    cost_q: Sequence[tuple[date, float]],
    cost_dur: Mapping[tuple[date, date], _DurationRow],
    as_of_dt: date,
) -> tuple[float | None, list[tuple[date, int]]]:
    """Direct `GrossProfit` TTM, else matched-window `Revenue_ttm - CostOfRevenue_ttm`."""
    direct = _ttm_value(gp_q, gp_dur, as_of_dt)
    if direct is not None:
        return _finite(direct[1]), [(direct[0], 210)]
    else:
        pass
    rev_ttm = _ttm_value(rev_q, rev_dur, as_of_dt)
    cost_ttm = _ttm_value(cost_q, cost_dur, as_of_dt)
    if rev_ttm is not None and cost_ttm is not None:
        if abs((rev_ttm[0] - cost_ttm[0]).days) <= 5:
            return _finite(rev_ttm[1] - cost_ttm[1]), [(rev_ttm[0], 210), (cost_ttm[0], 210)]
        else:
            return None, []
    else:
        return None, []


def _compute_matched_gp_ttm(
    gp_q: Sequence[tuple[date, float]],
    gp_dur: Mapping[tuple[date, date], _DurationRow],
    rev_q: Sequence[tuple[date, float]],
    rev_dur: Mapping[tuple[date, date], _DurationRow],
    cost_q: Sequence[tuple[date, float]],
    cost_dur: Mapping[tuple[date, date], _DurationRow],
    as_of_dt: date,
) -> float | None:
    val, _ = _compute_matched_gp_ttm_with_date(
        gp_q, gp_dur, rev_q, rev_dur, cost_q, cost_dur, as_of_dt
    )
    return val


def _compute_pit_snapshot_with_expiry(
    facts: Sequence[FinancialFact],
    as_of: str,
    *,
    already_first_reported: bool = False,
    split_events: Sequence[sb.SplitBasisEvent] | None = None,
    pit_basis: sb.ShareBasisReport | None = None,
    bad_cover_buckets: frozenset[tuple[date, str]] | None = None,
) -> tuple[PitFundamentalSnapshot, date]:
    """Compute a split-aligned first-reported PIT snapshot + exact cache expiry `valid_until`."""
    as_of_day = as_of[:10]
    as_of_dt = _parse_iso(as_of_day)
    if as_of_dt is None:
        return (
            PitFundamentalSnapshot(
                as_of=as_of_day,
                revenue_ttm=None,
                cost_ttm=None,
                gross_profit_ttm=None,
                ocf_ttm=None,
                capex_ttm=None,
                ni_ttm=None,
                eps_ttm=None,
                sbc_ttm=None,
                shares=None,
                shares_4q_ago=None,
                assets=None,
                equity=None,
                total_debt=None,
                rev_yoy_accel=None,
                eps_sue=None,
            ),
            date.max,
        )
    else:
        pass

    eff_split_events = (
        tuple(split_events) if split_events is not None else sb.infer_share_basis(facts).events
    )
    eff_pit_basis = (
        pit_basis
        if pit_basis is not None
        else sb.infer_share_basis(
            [f for f in facts if f.filed and len(f.filed) >= 10 and f.filed[:10] < as_of_day]
        )
    )
    eff_bad_cover = (
        bad_cover_buckets
        if bad_cover_buckets is not None
        else _find_multi_class_cover_bad(
            [f for f in facts if f.filed and len(f.filed) >= 10 and f.filed[:10] < as_of_day]
        )
    )

    eff_facts = (
        [f for f in facts if f.filed[:10] < as_of_day]
        if already_first_reported
        else filter_first_reported_facts(facts, as_of=as_of_day)
    )
    dur_map, inst_map = _group_first_reported_by_concept(
        eff_facts,
        split_events=eff_split_events,
        pit_basis=eff_pit_basis,
        bad_cover_buckets=eff_bad_cover,
    )

    rev_dur = _select_duration_dict(dur_map, REVENUE_CONCEPTS, "USD")
    cost_dur = _select_duration_dict(dur_map, COST_CONCEPTS, "USD")
    gp_dur = _select_duration_dict(dur_map, GROSS_PROFIT_CONCEPTS, "USD")
    ocf_dur = _select_duration_dict(dur_map, OCF_CONCEPTS, "USD")
    capex_dur = _select_duration_dict(dur_map, CAPEX_CONCEPTS, "USD")
    ni_dur = _select_duration_dict(dur_map, NI_CONCEPTS, "USD")
    eps_dur = _select_duration_dict(dur_map, EPS_CONCEPTS, "USD/shares")
    sbc_dur = _select_duration_dict(dur_map, SBC_CONCEPTS, "USD")
    shares_dur = _select_duration_dict(dur_map, DILUTED_SHARES_CONCEPTS, "shares")

    rev_q = _build_quarterly_series(rev_dur)
    cost_q = _build_quarterly_series(cost_dur)
    gp_q = _build_quarterly_series(gp_dur)
    ocf_q = _build_quarterly_series(ocf_dur)
    capex_q = _build_quarterly_series(capex_dur)
    ni_q = _build_quarterly_series(ni_dur)
    dil_shares_q = _build_shares_quarterly_series(shares_dur)
    eps_q = _build_eps_quarterly_series(eps_dur, ni_q, dil_shares_q)
    sbc_q = _build_quarterly_series(sbc_dur)

    rev_pair = _ttm_value(rev_q, rev_dur, as_of_dt)
    cost_pair = _ttm_value(cost_q, cost_dur, as_of_dt)
    gp_val, gp_exp = _compute_matched_gp_ttm_with_date(
        gp_q, gp_dur, rev_q, rev_dur, cost_q, cost_dur, as_of_dt
    )
    ocf_pair = _ttm_value(ocf_q, ocf_dur, as_of_dt)
    capex_pair = _ttm_value(capex_q, capex_dur, as_of_dt)
    ni_pair = _ttm_value(ni_q, ni_dur, as_of_dt)
    eps_pair = _ttm_value(eps_q, eps_dur, as_of_dt)
    sbc_pair = _ttm_value(sbc_q, sbc_dur, as_of_dt)

    assets_pair = _select_latest_instant(inst_map, ASSETS_CONCEPTS, "USD", as_of_dt)
    equity_pair = _select_latest_instant(inst_map, EQUITY_CONCEPTS, "USD", as_of_dt)
    debt_val = _compute_total_debt_at(inst_map, as_of_dt)
    shares_now, shares_prev, shares_exp = _select_shares_pair_with_dates(
        inst_map, shares_dur, as_of_dt
    )

    exp_dates: list[date] = []
    for pair in (rev_pair, cost_pair, ocf_pair, capex_pair, ni_pair, eps_pair, sbc_pair):
        if pair is not None:
            exp_dates.append(pair[0] + timedelta(days=210))
        else:
            pass
    for q_series in (rev_q, eps_q):
        fresh_q_ends = [d for d, _ in q_series if d <= as_of_dt]
        if fresh_q_ends:
            exp_dates.append(fresh_q_ends[-1] + timedelta(days=210))
        else:
            pass
    for src_d, age_lim in (*gp_exp, *shares_exp):
        exp_dates.append(src_d + timedelta(days=age_lim))
    for ipair in (assets_pair, equity_pair):
        if ipair is not None:
            exp_dates.append(ipair[0] + timedelta(days=420))
        else:
            pass
    # Conservative daily re-check if valid_until falls on or before as_of_dt (e.g. FY fallback).
    valid_until = min(exp_dates) if exp_dates else date.max

    snap = PitFundamentalSnapshot(
        as_of=as_of_day,
        revenue_ttm=_finite(rev_pair[1]) if rev_pair is not None else None,
        cost_ttm=_finite(cost_pair[1]) if cost_pair is not None else None,
        gross_profit_ttm=gp_val,
        ocf_ttm=_finite(ocf_pair[1]) if ocf_pair is not None else None,
        capex_ttm=_finite(abs(capex_pair[1])) if capex_pair is not None else None,
        ni_ttm=_finite(ni_pair[1]) if ni_pair is not None else None,
        eps_ttm=_finite(eps_pair[1]) if eps_pair is not None else None,
        sbc_ttm=_finite(sbc_pair[1]) if sbc_pair is not None else None,
        shares=shares_now,
        shares_4q_ago=shares_prev,
        assets=_finite(assets_pair[1]) if assets_pair is not None else None,
        equity=_finite(equity_pair[1]) if equity_pair is not None else None,
        total_debt=debt_val,
        rev_yoy_accel=_compute_rev_yoy_accel(rev_q, as_of_dt),
        eps_sue=_compute_eps_sue(eps_q, as_of_dt),
    )
    return snap, valid_until


def compute_pit_snapshot(
    facts: Sequence[FinancialFact],
    as_of: str,
    *,
    already_first_reported: bool = False,
    split_events: Sequence[sb.SplitBasisEvent] | None = None,
    pit_basis: sb.ShareBasisReport | None = None,
    bad_cover_buckets: frozenset[tuple[date, str]] | None = None,
) -> PitFundamentalSnapshot:
    """Compute a strict first-reported `filed + 1 session` split-aligned PIT snapshot."""
    snap, _ = _compute_pit_snapshot_with_expiry(
        facts,
        as_of,
        already_first_reported=already_first_reported,
        split_events=split_events,
        pit_basis=pit_basis,
        bad_cover_buckets=bad_cover_buckets,
    )
    return snap


def _prepare_sorted_first_reported(
    facts_by_symbol: Mapping[str, Sequence[FinancialFact]],
    symbols: Sequence[str],
) -> dict[str, tuple[list[str], list[FinancialFact]]]:
    """Pre-filter `10-Q/10-K` first-reported facts once and sort by `filed` for bisect reuse."""
    prepared: dict[str, tuple[list[str], list[FinancialFact]]] = {}
    for sym in symbols:
        raw = facts_by_symbol.get(sym)
        if not raw:
            continue
        else:
            pass
        first = filter_first_reported_facts(raw, as_of=None)
        if not first:
            continue
        else:
            pass
        first.sort(key=lambda f: (f.filed[:10], f.accn))
        filed_days = [f.filed[:10] for f in first]
        prepared[sym] = (filed_days, first)
    return prepared


# ---------------------------------------------------------------------------
# Cross-Sectional Sector-Neutral Normalization, Ranking & Deciles
# ---------------------------------------------------------------------------


def sector_neutral_zscore(
    values: np.ndarray,
    sectors: Sequence[str],
    *,
    min_group_size: int = 5,
    winsor_pct: float = 1.0,
    z_clip: float = 4.0,
) -> np.ndarray:
    """Compute causal sector-neutral z-scores (falls back to full universe for small sectors)."""
    n = int(values.size)
    out = np.full(n, np.nan, dtype=np.float64)
    finite_mask = np.isfinite(values)
    n_valid = int(np.sum(finite_mask))
    if n_valid < 2:
        return out
    else:
        pass

    vals = values.copy()
    if n_valid >= 20 and winsor_pct > 0.0:
        lo, hi = np.percentile(vals[finite_mask], [winsor_pct, 100.0 - winsor_pct])
        if math.isfinite(float(lo)) and math.isfinite(float(hi)) and float(hi) > float(lo):
            vals[finite_mask] = np.clip(vals[finite_mask], float(lo), float(hi))
        else:
            pass
    else:
        pass

    # Compute universe fallback mean/std once.
    u_mean = float(np.mean(vals[finite_mask]))
    u_std = float(np.std(vals[finite_mask], ddof=1))

    groups: dict[str, list[int]] = {}
    for idx in range(n):
        if finite_mask[idx]:
            groups.setdefault(sectors[idx], []).append(idx)
        else:
            pass

    for idxs in groups.values():
        idx_arr = np.asarray(idxs, dtype=np.int64)
        g_vals = vals[idx_arr]
        if idx_arr.size >= min_group_size:
            g_mean = float(np.mean(g_vals))
            g_std = float(np.std(g_vals, ddof=1))
            if math.isfinite(g_std) and g_std > _EPS:
                out[idx_arr] = np.clip((g_vals - g_mean) / g_std, -z_clip, z_clip)
            else:
                out[idx_arr] = 0.0
        elif math.isfinite(u_std) and u_std > _EPS:
            out[idx_arr] = np.clip((g_vals - u_mean) / u_std, -z_clip, z_clip)
        else:
            pass
    return np.where(np.isfinite(out), out, np.nan)


def _rank_pct_and_decile(z_row: np.ndarray) -> tuple[np.ndarray, list[int | None]]:
    n = int(z_row.size)
    ranks_pct = np.full(n, np.nan, dtype=np.float64)
    deciles: list[int | None] = [None] * n
    mask = np.isfinite(z_row)
    cnt = int(np.sum(mask))
    if cnt < 2:
        return ranks_pct, deciles
    else:
        pass
    ranked = stats.rankdata(z_row[mask], method="average")
    pcts = (ranked - 1.0) / float(cnt - 1)
    ranks_pct[mask] = pcts
    valid_idxs = np.flatnonzero(mask)
    for pos, idx in enumerate(valid_idxs.tolist()):
        p = float(pcts[pos])
        dec = int(min(10, max(1, math.floor(p * 10.0) + 1)))
        deciles[idx] = dec
    return ranks_pct, deciles


def _blend_equal_z_legs(
    legs: Sequence[np.ndarray],
    sectors: Sequence[str],
    *,
    min_group_size: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Equal-weight sector-neutral z-score blend of factor legs; returns `(raw_blend, z_final)`."""
    n = int(legs[0].size) if legs else 0
    if n == 0:
        return np.empty(0, dtype=np.float64), np.empty(0, dtype=np.float64)
    else:
        pass
    z_legs = [sector_neutral_zscore(leg, sectors, min_group_size=min_group_size) for leg in legs]
    stack = np.vstack(z_legs)
    finite_cnt = np.sum(np.isfinite(stack), axis=0)
    safe_sum = np.nansum(np.where(np.isfinite(stack), stack, 0.0), axis=0)
    raw_blend = np.where(finite_cnt > 0, safe_sum / np.maximum(finite_cnt, 1), np.nan)
    z_final = sector_neutral_zscore(raw_blend, sectors, min_group_size=min_group_size)
    return raw_blend, z_final


# ---------------------------------------------------------------------------
# Price Factor Kernels (Strictly Causal `<= t`)
# ---------------------------------------------------------------------------


def _compute_price_factors_on_dates(
    prices_2d: np.ndarray,
    returns_2d: np.ndarray,
    date_indices: Sequence[int],
    sectors: Sequence[str],
    *,
    min_group_size: int,
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Compute `F1_MOM` and `F2_LOW_RISK` raw & sector-neutral z matrices `(K, N)`."""
    k_len = len(date_indices)
    n_cols = int(prices_2d.shape[1]) if prices_2d.ndim == 2 else 0
    f1_raw = np.full((k_len, n_cols), np.nan, dtype=np.float64)
    f1_z = np.full((k_len, n_cols), np.nan, dtype=np.float64)
    f2_raw = np.full((k_len, n_cols), np.nan, dtype=np.float64)
    f2_z = np.full((k_len, n_cols), np.nan, dtype=np.float64)

    for row_i, t in enumerate(date_indices):
        mom_row = np.full(n_cols, np.nan, dtype=np.float64)
        nsig_row = np.full(n_cols, np.nan, dtype=np.float64)
        ndd_row = np.full(n_cols, np.nan, dtype=np.float64)

        if t >= 252:
            p_21 = prices_2d[t - 21]
            p_252 = prices_2d[t - 252]
            r63 = returns_2d[t - 62 : t + 1]
            r252 = returns_2d[t - 251 : t + 1]
            p252_win = prices_2d[t - 251 : t + 1]

            for j in range(n_cols):
                p_end = float(p_21[j])
                p_beg = float(p_252[j])
                if math.isfinite(p_end) and math.isfinite(p_beg) and p_beg > 0.0 and p_end > 0.0:
                    r63_col = r63[:, j]
                    if int(np.sum(np.isfinite(r63_col))) >= 50:
                        sig63 = float(np.nanstd(r63_col, ddof=1)) * math.sqrt(TRADING_DAYS)
                        if math.isfinite(sig63) and sig63 > 1e-8:
                            mom_row[j] = ((p_end / p_beg) - 1.0) / sig63
                        else:
                            pass
                    else:
                        pass
                else:
                    pass

                r252_col = r252[:, j]
                if int(np.sum(np.isfinite(r252_col))) >= 200:
                    sig252 = float(np.nanstd(r252_col, ddof=1)) * math.sqrt(TRADING_DAYS)
                    if math.isfinite(sig252) and sig252 > 1e-8:
                        nsig_row[j] = -sig252
                    else:
                        pass
                else:
                    pass

                pw = p252_win[:, j]
                ok_p = np.isfinite(pw) & (pw > 0.0)
                if int(np.sum(ok_p)) >= 200:
                    valid_pw = pw[ok_p]
                    run_max = np.maximum.accumulate(valid_pw)
                    dd_mag = float(np.max(1.0 - (valid_pw / run_max)))
                    if math.isfinite(dd_mag):
                        ndd_row[j] = -dd_mag
                    else:
                        pass
                else:
                    pass
        else:
            pass

        f1_raw[row_i] = mom_row
        f1_z[row_i] = sector_neutral_zscore(mom_row, sectors, min_group_size=min_group_size)
        raw2, z2 = _blend_equal_z_legs([nsig_row, ndd_row], sectors, min_group_size=min_group_size)
        f2_raw[row_i] = raw2
        f2_z[row_i] = z2

    return {
        "F1_MOM": (f1_raw, f1_z),
        "F2_LOW_RISK": (f2_raw, f2_z),
    }


def _choose_f4_denom_basis(snapshots: Sequence[PitFundamentalSnapshot | None]) -> DenomBasis:
    active_count = 0
    assets_count = 0
    for snap in snapshots:
        if snap is None:
            continue
        else:
            pass
        has_any_fund = (
            snap.revenue_ttm is not None
            or snap.ocf_ttm is not None
            or snap.ni_ttm is not None
            or snap.equity is not None
            or snap.assets is not None
        )
        if not has_any_fund:
            continue
        else:
            pass
        active_count += 1
        if snap.assets is not None and snap.assets > 0.0:
            assets_count += 1
        else:
            pass
    if active_count > 0 and (float(assets_count) / float(active_count)) >= ASSETS_COVERAGE_SWITCH:
        return "total_assets"
    else:
        return "book_capital_proxy"


def _compute_fundamental_factors_on_dates(
    dates: Sequence[str],
    symbols: Sequence[str],
    prices_2d: np.ndarray,
    facts_by_symbol: Mapping[str, Sequence[FinancialFact]],
    date_indices: Sequence[int],
    sectors: Sequence[str],
    *,
    min_group_size: int = 5,
) -> tuple[dict[str, tuple[np.ndarray, np.ndarray]], DenomBasis]:
    """Compute PIT `F3..F6` raw & sector-neutral z matrices `(K, N)` and panel `denom_basis`."""
    k_len = len(date_indices)
    n_cols = len(symbols)
    out_raw: dict[str, np.ndarray] = {
        fid: np.full((k_len, n_cols), np.nan, dtype=np.float64)
        for fid in ("F3_VALUE", "F4_QUALITY", "F5_FUND_MOM", "F6_ISSUANCE")
    }
    out_z: dict[str, np.ndarray] = {
        fid: np.full((k_len, n_cols), np.nan, dtype=np.float64)
        for fid in ("F3_VALUE", "F4_QUALITY", "F5_FUND_MOM", "F6_ISSUANCE")
    }

    prepared = _prepare_sorted_first_reported(facts_by_symbol, symbols)
    raw_prepared: dict[
        str, tuple[list[str], list[FinancialFact], tuple[sb.SplitBasisEvent, ...]]
    ] = {}
    for sym in symbols:
        raw_list = facts_by_symbol.get(sym)
        if not raw_list:
            continue
        else:
            pass
        sorted_raw = sorted(
            (f for f in raw_list if f.filed and len(f.filed) >= 10),
            key=lambda f: (f.filed[:10], f.accn),
        )
        if not sorted_raw:
            continue
        else:
            pass
        raw_filed = [f.filed[:10] for f in sorted_raw]
        split_evs = sb.infer_share_basis(sorted_raw).events
        raw_prepared[sym] = (raw_filed, sorted_raw, split_evs)

    cached_count: dict[str, int] = {sym: -1 for sym in prepared}
    cached_raw_count: dict[str, int] = {sym: -1 for sym in prepared}
    cached_valid_until: dict[str, date] = {sym: date.min for sym in prepared}
    cached_snap: dict[str, PitFundamentalSnapshot] = {}

    basis_counts: dict[DenomBasis, int] = {"total_assets": 0, "book_capital_proxy": 0}

    for row_i, t in enumerate(date_indices):
        as_of_day = dates[t][:10]
        as_of_dt = _parse_iso(as_of_day) or date.max
        snaps: list[PitFundamentalSnapshot | None] = [None] * n_cols
        for j, sym in enumerate(symbols):
            entry = prepared.get(sym)
            raw_entry = raw_prepared.get(sym)
            if entry is None or raw_entry is None:
                continue
            else:
                pass
            filed_days, sorted_facts = entry
            raw_filed, sorted_raw, split_evs = raw_entry
            cut = bisect_left(filed_days, as_of_day)
            if cut == 0:
                continue
            else:
                pass
            raw_cut = bisect_left(raw_filed, as_of_day)
            if (
                cached_count[sym] != cut
                or cached_raw_count[sym] != raw_cut
                or as_of_dt > cached_valid_until[sym]
            ):
                pit_slice = sorted_raw[:raw_cut]
                pit_basis = sb.infer_share_basis(pit_slice)
                bad_cover = _find_multi_class_cover_bad(pit_slice)
                snap_obj, valid_until = _compute_pit_snapshot_with_expiry(
                    sorted_facts[:cut],
                    as_of_day,
                    already_first_reported=True,
                    split_events=split_evs,
                    pit_basis=pit_basis,
                    bad_cover_buckets=bad_cover,
                )
                cached_snap[sym] = snap_obj
                cached_count[sym] = cut
                cached_raw_count[sym] = raw_cut
                cached_valid_until[sym] = valid_until
            else:
                pass
            snaps[j] = cached_snap[sym]

        denom_basis = _choose_f4_denom_basis(snaps)
        basis_counts[denom_basis] += 1

        fcf_y = np.full(n_cols, np.nan, dtype=np.float64)
        e_p = np.full(n_cols, np.nan, dtype=np.float64)
        gp_d = np.full(n_cols, np.nan, dtype=np.float64)
        neg_acc = np.full(n_cols, np.nan, dtype=np.float64)
        rev_acc = np.full(n_cols, np.nan, dtype=np.float64)
        eps_sue = np.full(n_cols, np.nan, dtype=np.float64)
        neg_dshr = np.full(n_cols, np.nan, dtype=np.float64)
        neg_sbc = np.full(n_cols, np.nan, dtype=np.float64)

        for j in range(n_cols):
            snap = snaps[j]
            close_j = float(prices_2d[t, j])
            if snap is None:
                continue
            else:
                pass
            has_close = math.isfinite(close_j) and close_j > 0.0
            mcap = (
                snap.shares * close_j
                if (has_close and snap.shares is not None and snap.shares > 0.0)
                else None
            )

            # F3 VALUE: FCF yield & E/P
            if (
                mcap is not None
                and mcap > _EPS
                and snap.ocf_ttm is not None
                and snap.capex_ttm is not None
            ):
                fcf_y[j] = (snap.ocf_ttm - snap.capex_ttm) / mcap
            else:
                pass
            if has_close and snap.eps_ttm is not None:
                e_p[j] = snap.eps_ttm / close_j
            elif mcap is not None and mcap > _EPS and snap.ni_ttm is not None:
                e_p[j] = snap.ni_ttm / mcap
            else:
                pass

            # F4 QUALITY: +GP / denom and -(NI - OCF) / denom
            if denom_basis == "total_assets":
                denom: float | None = (
                    snap.assets if (snap.assets is not None and snap.assets > _EPS) else None
                )
            else:
                if snap.equity is not None:
                    debt_add = snap.total_debt if snap.total_debt is not None else 0.0
                    bc = snap.equity + debt_add
                    denom = bc if (math.isfinite(bc) and bc > _EPS) else None
                else:
                    denom = None

            if denom is not None:
                if snap.gross_profit_ttm is not None:
                    gp_d[j] = snap.gross_profit_ttm / denom
                else:
                    pass
                if snap.ni_ttm is not None and snap.ocf_ttm is not None:
                    neg_acc[j] = -((snap.ni_ttm - snap.ocf_ttm) / denom)
                else:
                    pass
            else:
                pass

            # F5 FUND_MOM: TTM Rev YoY accel + EPS seasonal-RW SUE
            if snap.rev_yoy_accel is not None:
                rev_acc[j] = snap.rev_yoy_accel
            else:
                pass
            if snap.eps_sue is not None:
                eps_sue[j] = snap.eps_sue
            else:
                pass

            # F6 ISSUANCE: -delta_shares_12m + -SBC / Rev
            if (
                snap.shares is not None
                and snap.shares_4q_ago is not None
                and snap.shares_4q_ago > _EPS
            ):
                neg_dshr[j] = -((snap.shares / snap.shares_4q_ago) - 1.0)
            else:
                pass
            if (
                snap.sbc_ttm is not None
                and snap.revenue_ttm is not None
                and snap.revenue_ttm > _EPS
            ):
                neg_sbc[j] = -(snap.sbc_ttm / snap.revenue_ttm)
            else:
                pass

        for fid, legs in (
            ("F3_VALUE", (fcf_y, e_p)),
            ("F4_QUALITY", (gp_d, neg_acc)),
            ("F5_FUND_MOM", (rev_acc, eps_sue)),
            ("F6_ISSUANCE", (neg_dshr, neg_sbc)),
        ):
            raw_b, z_b = _blend_equal_z_legs(legs, sectors, min_group_size=min_group_size)
            out_raw[fid][row_i] = raw_b
            out_z[fid][row_i] = z_b

    dominant_basis: DenomBasis = (
        "total_assets"
        if basis_counts["total_assets"] >= basis_counts["book_capital_proxy"]
        and basis_counts["total_assets"] > 0
        else "book_capital_proxy"
    )
    return {fid: (out_raw[fid], out_z[fid]) for fid in out_raw}, dominant_basis


def compute_composite_matrix(
    factor_z_map: Mapping[str, np.ndarray],
    factor_ids: Sequence[str],
    sectors: Sequence[str],
    *,
    min_group_size: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Equal-weight composite of available sector-neutral z-scores (ZERO fitted weights)."""
    available = [factor_z_map[fid] for fid in factor_ids if fid in factor_z_map]
    if not available:
        return np.empty((0, 0), dtype=np.float64), np.empty((0, 0), dtype=np.float64)
    else:
        pass
    k_len, n_cols = available[0].shape
    comp_raw = np.full((k_len, n_cols), np.nan, dtype=np.float64)
    comp_z = np.full((k_len, n_cols), np.nan, dtype=np.float64)
    for row_i in range(k_len):
        rows = np.vstack([mat[row_i] for mat in available])
        cnt = np.sum(np.isfinite(rows), axis=0)
        tot = np.nansum(np.where(np.isfinite(rows), rows, 0.0), axis=0)
        raw_row = np.where(cnt > 0, tot / np.maximum(cnt, 1), np.nan)
        comp_raw[row_i] = raw_row
        comp_z[row_i] = sector_neutral_zscore(raw_row, sectors, min_group_size=min_group_size)
    return comp_raw, comp_z


# ---------------------------------------------------------------------------
# Panel Matrix Builder & Live Cross-Section Scoring
# ---------------------------------------------------------------------------


def build_panel_returns(prices_2d: np.ndarray) -> np.ndarray:
    """Strictly causal close-to-close simple returns (`NaN` where prior/current invalid)."""
    t_len, n_cols = prices_2d.shape
    rets = np.full((t_len, n_cols), np.nan, dtype=np.float64)
    if t_len < 2:
        return rets
    else:
        pass
    prev_p = prices_2d[:-1]
    curr_p = prices_2d[1:]
    ok = np.isfinite(prev_p) & np.isfinite(curr_p) & (prev_p > 0.0) & (curr_p > 0.0)
    safe_prev = np.where(ok, prev_p, 1.0)
    raw_r = np.where(ok, (curr_p / safe_prev) - 1.0, np.nan)
    rets[1:] = np.where(np.isfinite(raw_r), raw_r, np.nan)
    return rets


def compute_cs_panel_factors(
    dates: Sequence[str],
    symbols: Sequence[str],
    prices_2d: np.ndarray,
    *,
    tier: FactorTier,
    sectors: Sequence[str],
    facts_by_symbol: Mapping[str, Sequence[FinancialFact]] | None = None,
    date_indices: Sequence[int] | None = None,
    returns_2d: np.ndarray | None = None,
) -> tuple[dict[str, tuple[np.ndarray, np.ndarray]], DenomBasis | None]:
    """Compute canonical factor matrices `(K, N)` for Tier A (`F1,F2`) or Tier B (`F1..F6`)."""
    eff_rets = returns_2d if returns_2d is not None else build_panel_returns(prices_2d)
    eff_idx = list(date_indices) if date_indices is not None else list(range(len(dates)))
    min_grp = 4 if tier == "A" else 5

    matrices = _compute_price_factors_on_dates(
        prices_2d, eff_rets, eff_idx, sectors, min_group_size=min_grp
    )
    denom_basis: DenomBasis | None = None
    if tier == "B" and facts_by_symbol is not None:
        fund_mats, denom_basis = _compute_fundamental_factors_on_dates(
            dates,
            symbols,
            prices_2d,
            facts_by_symbol,
            eff_idx,
            sectors,
            min_group_size=min_grp,
        )
        matrices.update(fund_mats)
        comp_ids: tuple[str, ...] = FACTOR_IDS_TIER_B
    elif tier == "B":
        comp_ids = FACTOR_IDS_TIER_A
    else:
        comp_ids = FACTOR_IDS_TIER_A

    z_only = {fid: pair[1] for fid, pair in matrices.items()}
    matrices[COMPOSITE_ID] = compute_composite_matrix(
        z_only, comp_ids, sectors, min_group_size=min_grp
    )
    return matrices, denom_basis


def score_cross_section_at_index(
    as_of: str,
    tier: FactorTier,
    symbols: Sequence[str],
    factor_matrices: Mapping[str, tuple[np.ndarray, np.ndarray]],
    row_idx: int,
) -> list[CsScoreRow]:
    """Emit typed `CsScoreRow` records for a single evaluated date index."""
    out: list[CsScoreRow] = []
    for factor_id, (raw_mat, z_mat) in factor_matrices.items():
        if row_idx < 0 or row_idx >= raw_mat.shape[0]:
            continue
        else:
            pass
        raw_row = raw_mat[row_idx]
        z_row = z_mat[row_idx]
        rank_pcts, deciles = _rank_pct_and_decile(z_row)
        for j, sym in enumerate(symbols):
            raw_v = _finite(float(raw_row[j]))
            z_v = _finite(float(z_row[j]))
            rp_v = _finite(float(rank_pcts[j]))
            out.append(
                CsScoreRow(
                    as_of=as_of[:10],
                    tier=tier,
                    symbol=sym,
                    factor_id=factor_id,
                    raw=raw_v,
                    z_sector_neutral=z_v,
                    rank_pct=rp_v,
                    decile=deciles[j],
                )
            )
    return out


# ---------------------------------------------------------------------------
# Horizon-Aligned Quintile L/S + Fixed `hac_alpha_ok` + `factor-proto-v1`
# ---------------------------------------------------------------------------


def _spearman_safe(xs: np.ndarray, ys: np.ndarray, *, min_obs: int = 5) -> float | None:
    mask = np.isfinite(xs) & np.isfinite(ys)
    cnt = int(np.sum(mask))
    if cnt < min_obs:
        return None
    else:
        pass
    xr = stats.rankdata(xs[mask], method="average")
    yr = stats.rankdata(ys[mask], method="average")
    dx = xr - float(np.mean(xr))
    dy = yr - float(np.mean(yr))
    denom = math.sqrt(float(np.dot(dx, dx)) * float(np.dot(dy, dy)))
    if denom <= _EPS:
        return None
    else:
        return _finite(max(-1.0, min(1.0, float(np.dot(dx, dy)) / denom)))


def _newey_west_mean_t(series: Sequence[float], *, lag: int) -> float | None:
    """Newey-West Bartlett HAC t-statistic for H0: mean(series) == 0."""
    n = len(series)
    if n < 10:
        return None
    else:
        pass
    arr = np.asarray(series, dtype=np.float64)
    if not bool(np.all(np.isfinite(arr))):
        arr = arr[np.isfinite(arr)]
        n = int(arr.size)
        if n < 10:
            return None
        else:
            pass
    else:
        pass
    mu = float(np.mean(arr))
    c = arr - mu
    gamma_0 = float(np.dot(c, c)) / float(n)
    if not math.isfinite(gamma_0) or gamma_0 <= 1e-18:
        return None
    else:
        pass
    eff_lag = max(0, min(int(lag), n - 2))
    denom_w = float(eff_lag + 1)
    lrv = gamma_0
    for k in range(1, eff_lag + 1):
        cov_k = float(np.dot(c[k:], c[:-k])) / float(n)
        lrv += 2.0 * (1.0 - float(k) / denom_w) * cov_k
    if not math.isfinite(lrv) or lrv <= 1e-18:
        return None
    else:
        pass
    se = math.sqrt(lrv / float(n))
    if not math.isfinite(se) or se <= _EPS:
        return None
    else:
        return _finite(mu / se)


def compute_forward_cum_returns(rets_2d: np.ndarray, horizon: int) -> np.ndarray:
    """Exact compounded forward `horizon`-session returns from close `t` to `t + horizon`."""
    t_len, n_cols = rets_2d.shape
    fwd = np.full((t_len, n_cols), np.nan, dtype=np.float64)
    if t_len <= horizon or horizon < 1:
        return fwd
    else:
        pass
    valid = np.isfinite(rets_2d) & (rets_2d > -1.0)
    log_r = np.where(valid, np.log1p(np.where(valid, rets_2d, 0.0)), 0.0)
    cs_log = np.zeros((t_len + 1, n_cols), dtype=np.float64)
    np.cumsum(log_r, axis=0, out=cs_log[1:])
    bad_cs = np.zeros((t_len + 1, n_cols), dtype=np.int64)
    np.cumsum((~valid).astype(np.int64), axis=0, out=bad_cs[1:])

    sum_log = cs_log[horizon + 1 :] - cs_log[1 : t_len - horizon + 1]
    ok_fwd = (bad_cs[horizon + 1 :] - bad_cs[1 : t_len - horizon + 1]) == 0
    vals = np.expm1(np.clip(sum_log, -50.0, 50.0))
    fwd[: t_len - horizon] = np.where(ok_fwd & np.isfinite(vals), vals, np.nan)
    return fwd


def build_quintile_ls_daily_series(
    signal_rows: np.ndarray,
    rebalance_indices: Sequence[int],
    returns_2d: np.ndarray,
    *,
    rebalance_step: int,
    one_way_cost_bps: float,
) -> tuple[np.ndarray, np.ndarray, list[float], list[float], list[list[float]]]:
    """Horizon-aligned non-overlapping EW quintile `Q5 - Q1` daily MTM portfolio.

    Returns `(gross_daily, net_daily, period_net_spreads, period_turnovers, quintile_period_rets)`.
    Weights computed at close `t_r` apply strictly to `t_r + 1 .. min(t_r + step, T - 1)`.
    """
    t_len, n_cols = returns_2d.shape
    gross_daily = np.full(t_len, np.nan, dtype=np.float64)
    net_daily = np.full(t_len, np.nan, dtype=np.float64)
    period_net: list[float] = []
    period_turns: list[float] = []
    q_rets: list[list[float]] = [[] for _ in range(5)]

    cost_rate = max(0.0, float(one_way_cost_bps)) / 10_000.0
    prev_w = np.zeros(n_cols, dtype=np.float64)

    for row_i, t_r in enumerate(rebalance_indices):
        if t_r >= t_len - 1:
            continue
        else:
            pass
        s_row = signal_rows[row_i]
        finite_idx = np.flatnonzero(np.isfinite(s_row))
        cnt = int(finite_idx.size)
        if cnt < 2:
            continue
        else:
            pass

        order = finite_idx[np.argsort(s_row[finite_idx], kind="mergesort")]
        w_new = np.zeros(n_cols, dtype=np.float64)
        if cnt >= 5:
            q_splits = np.array_split(order, 5)
            low_idx = q_splits[0]
            high_idx = q_splits[4]
        else:
            half = max(1, cnt // 2)
            low_idx = order[:half]
            high_idx = order[-half:]
            q_splits = [low_idx, low_idx, order, high_idx, high_idx]

        w_new[high_idx] = 1.0 / float(high_idx.size)
        w_new[low_idx] = -1.0 / float(low_idx.size)
        # One-way turnover averaged across gross-2 L/S legs (`0.5 * L1_change`).
        l1_change = float(np.sum(np.abs(w_new - prev_w)))
        period_turns.append(0.5 * l1_change)
        entry_cost = cost_rate * l1_change
        prev_w = w_new

        end_excl = min(t_len, t_r + rebalance_step + 1)
        cum_net = 1.0
        has_day = False
        for d in range(t_r + 1, end_excl):
            r_d = returns_2d[d]
            active_w = w_new != 0.0
            if bool(np.any(active_w & ~np.isfinite(r_d))):
                # Re-normalize across surviving finite holdings in each leg (zero future leakage).
                ok_l = (w_new > 0.0) & np.isfinite(r_d)
                ok_s = (w_new < 0.0) & np.isfinite(r_d)
                if bool(np.any(ok_l)) and bool(np.any(ok_s)):
                    rp = float(np.mean(r_d[ok_l]) - np.mean(r_d[ok_s]))
                else:
                    continue
            else:
                rp = float(np.dot(w_new, np.where(active_w, r_d, 0.0)))
            if not math.isfinite(rp):
                continue
            else:
                pass
            c_t = entry_cost if not has_day else 0.0
            gross_daily[d] = rp
            net_daily[d] = rp - c_t
            cum_net *= max(1e-6, 1.0 + rp - c_t)
            has_day = True

        if has_day:
            period_net.append(cum_net - 1.0)
        else:
            pass

        if cnt >= 5 and t_r + rebalance_step < t_len:
            for qi in range(5):
                q_idx = q_splits[qi]
                if q_idx.size == 0:
                    continue
                else:
                    pass
                r_win = returns_2d[t_r + 1 : t_r + rebalance_step + 1, q_idx]
                ok_col = np.all(np.isfinite(r_win) & (r_win > -1.0), axis=0)
                if bool(np.any(ok_col)):
                    col_cum = np.expm1(np.sum(np.log1p(r_win[:, ok_col]), axis=0))
                    q_rets[qi].append(float(np.mean(col_cum)))
                else:
                    pass
        else:
            pass

    return gross_daily, net_daily, period_net, period_turns, q_rets


def regress_ew_and_spy(
    daily_returns: np.ndarray,
    panel_returns_2d: np.ndarray,
    spy_returns: np.ndarray | None,
    *,
    hac_lag: int,
) -> qm.FactorOlsResult:
    """Regress daily L/S spread strictly on `EW-universe + SPY` with Newey-West lag `= h`."""
    t_len = int(daily_returns.size)
    # Causal equal-weight universe return across all assets finite on day t.
    ew_ret = np.full(t_len, np.nan, dtype=np.float64)
    for t in range(t_len):
        row = panel_returns_2d[t]
        m = np.isfinite(row)
        if bool(np.any(m)):
            ew_ret[t] = float(np.mean(row[m]))
        else:
            pass

    facs_full: dict[str, np.ndarray] = {"EW_UNIVERSE": ew_ret}
    if spy_returns is not None and spy_returns.shape == (t_len,):
        facs_full["SPY"] = spy_returns
    else:
        pass

    joint = np.isfinite(daily_returns) & np.isfinite(ew_ret)
    if "SPY" in facs_full:
        joint_both = joint & np.isfinite(facs_full["SPY"])
        if int(np.sum(joint_both)) >= 32:
            res_both = qm.compute_factor_ols(
                daily_returns[joint_both],
                {k: v[joint_both] for k, v in facs_full.items()},
                hac_lag=hac_lag,
            )
            if res_both.valid and res_both.missing_reason != "collinear_factors":
                return res_both
            else:
                pass
        else:
            pass
    else:
        pass

    if int(np.sum(joint)) >= 31:
        return qm.compute_factor_ols(
            daily_returns[joint],
            {"EW_UNIVERSE": ew_ret[joint]},
            hac_lag=hac_lag,
        )
    else:
        return qm.compute_factor_ols(
            np.empty(0, dtype=np.float64),
            {"EW_UNIVERSE": np.empty(0, dtype=np.float64)},
            hac_lag=hac_lag,
        )


def _compute_data_sha(
    factor_id: str,
    tier: FactorTier,
    protocol: str,
    split: EvalSplit,
    dates: Sequence[str],
    symbols: Sequence[str],
    n_dates: int,
) -> str:
    payload = {
        "factor_id": factor_id,
        "tier": tier,
        "protocol": protocol,
        "split": split,
        "start": dates[0] if dates else None,
        "end": dates[-1] if dates else None,
        "n_sessions": len(dates),
        "symbols": list(symbols),
        "n_dates": n_dates,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def evaluate_cs_factor_proto_v1(
    factor_id: str,
    dates: Sequence[str],
    symbols: Sequence[str],
    signal_full_2d: np.ndarray,
    returns_2d: np.ndarray,
    *,
    tier: FactorTier,
    spy_returns: np.ndarray | None = None,
    rebalance_step: int | None = None,
    one_way_cost_bps: float | None = None,
    is_ast_mined: bool = False,
    accepted_signals: Mapping[str, np.ndarray] | None = None,
    max_date_exclusive: str | None = None,
    embargo_sessions: int = EMBARGO_SESSIONS,
    denom_basis: DenomBasis | None = None,
    _already_embargoed_dev_only: bool = False,
) -> CsFactorEvalResult:
    """Evaluate a cross-sectional factor strictly under `factor-proto-v1` (Dev-only).

    Invariant: Tier B (`live_rank_only_survivorship_unverified`) can NEVER return `promoted`.
    """
    eff_embargo = max(EMBARGO_SESSIONS, int(embargo_sessions))
    if max_date_exclusive is not None and max_date_exclusive > DEV_OOS_START:
        raise ValueError(
            f"OOS_SEAL_VIOLATION: max_date_exclusive {max_date_exclusive!r} exceeds "
            f"DEV_OOS_START {DEV_OOS_START!r}"
        )
    else:
        pass
    eff_cutoff = (
        DEV_OOS_START if max_date_exclusive is None else min(max_date_exclusive, DEV_OOS_START)
    )
    surv_status = TIER_A_SURVIVORSHIP_STATUS if tier == "A" else TIER_B_SURVIVORSHIP_STATUS

    eff_step = (
        int(rebalance_step)
        if rebalance_step is not None
        else (TIER_A_REBALANCE_STEP if tier == "A" else TIER_B_REBALANCE_STEP)
    )
    eff_cost_bps = (
        float(one_way_cost_bps)
        if one_way_cost_bps is not None
        else (TIER_A_ONE_WAY_COST_BPS if tier == "A" else TIER_B_ONE_WAY_COST_BPS)
    )
    min_median_n = TIER_A_MIN_MEDIAN_N if tier == "A" else TIER_B_MIN_MEDIAN_N
    min_ic = TIER_A_MIN_IC if tier == "A" else TIER_B_MIN_IC
    min_ic_hac_t = PROTO_MIN_IC_HAC_T_AST if is_ast_mined else PROTO_MIN_IC_HAC_T_CANONICAL

    # Physical hard truncation: strictly < eff_cutoff minus >= 21 embargo sessions.
    keep = [i for i, d in enumerate(dates) if d[:10] < eff_cutoff]
    if _already_embargoed_dev_only:
        if any(d[:10] >= eff_cutoff for d in dates):
            raise ValueError(
                f"OOS_SEAL_VIOLATION: pre-embargoed panel contains date >= {eff_cutoff!r}"
            )
        else:
            pass
        min_keep = eff_step + 2
    else:
        min_keep = eff_embargo + eff_step + 2
    if len(keep) < min_keep:
        data_sha = _compute_data_sha(factor_id, tier, FACTOR_PROTOCOL_V1, "dev", (), symbols, 0)
        return CsFactorEvalResult(
            factor_id=factor_id,
            protocol=FACTOR_PROTOCOL_V1,
            split="dev",
            tier=tier,
            n_dates=0,
            median_n=None,
            ic_mean=None,
            ic_ir=None,
            ic_hac_t=None,
            mono_rho=None,
            qspread_net_ann=None,
            qspread_hac_t=None,
            turnover=None,
            decay63=None,
            max_corr=None,
            marginal_ic_t=None,
            rolling_3y_pos_frac=None,
            subperiod_pos_count=0,
            verdict="insufficient_data",
            fail_reasons=("insufficient_sessions",),
            checks={"n_dates_ok": False, "median_n_ok": False},
            data_sha=data_sha,
            denom_basis=denom_basis,
            missing_reason="insufficient_sessions",
            survivorship_status=surv_status,
        )
    else:
        pass

    if not _already_embargoed_dev_only:
        keep = keep[: len(keep) - eff_embargo]
    else:
        pass
    idx_arr = np.asarray(keep, dtype=np.int64)
    d_dev = [dates[i][:10] for i in keep]
    sig_dev = signal_full_2d[idx_arr]
    ret_dev = returns_2d[idx_arr]
    spy_dev = spy_returns[idx_arr] if spy_returns is not None else None

    fwd_h = compute_forward_cum_returns(ret_dev, eff_step)
    fwd_63 = compute_forward_cum_returns(ret_dev, 63)

    # Non-overlapping rebalance indices starting from first row with >= 2 finite signals.
    row_counts = np.sum(np.isfinite(sig_dev), axis=1)
    active_rows = np.flatnonzero(row_counts >= 2)
    if active_rows.size == 0:
        data_sha = _compute_data_sha(factor_id, tier, FACTOR_PROTOCOL_V1, "dev", d_dev, symbols, 0)
        return CsFactorEvalResult(
            factor_id=factor_id,
            protocol=FACTOR_PROTOCOL_V1,
            split="dev",
            tier=tier,
            n_dates=0,
            median_n=None,
            ic_mean=None,
            ic_ir=None,
            ic_hac_t=None,
            mono_rho=None,
            qspread_net_ann=None,
            qspread_hac_t=None,
            turnover=None,
            decay63=None,
            max_corr=None,
            marginal_ic_t=None,
            rolling_3y_pos_frac=None,
            subperiod_pos_count=0,
            verdict="insufficient_data",
            fail_reasons=("all_nan_signal",),
            checks={"n_dates_ok": False, "median_n_ok": False},
            data_sha=data_sha,
            denom_basis=denom_basis,
            missing_reason="all_nan_signal",
            survivorship_status=surv_status,
        )
    else:
        pass

    first_valid = int(active_rows[0])
    reb_indices = list(range(first_valid, len(d_dev) - eff_step, eff_step))
    ic_vals: list[float] = []
    ic63_vals: list[float] = []
    n_obs_list: list[int] = []
    valid_reb_indices: list[int] = []
    ic_date_indices: list[int] = []

    for t_r in reb_indices:
        s_r = sig_dev[t_r]
        f_r = fwd_h[t_r]
        mask = np.isfinite(s_r) & np.isfinite(f_r)
        cnt = int(np.sum(mask))
        if cnt < 5:
            continue
        else:
            pass
        ic_v = _spearman_safe(s_r, f_r, min_obs=5)
        if ic_v is not None:
            ic_vals.append(ic_v)
            n_obs_list.append(cnt)
            valid_reb_indices.append(t_r)
            ic_date_indices.append(t_r)
        else:
            pass
        if t_r + 63 < len(d_dev):
            ic63_v = _spearman_safe(s_r, fwd_63[t_r], min_obs=5)
            if ic63_v is not None:
                ic63_vals.append(ic63_v)
            else:
                pass
        else:
            pass

    n_dates = len(ic_vals)
    median_n = _finite(float(np.median(n_obs_list))) if n_obs_list else None
    periods_per_year = TRADING_DAYS / float(eff_step)
    if n_dates >= 2:
        ic_arr = np.asarray(ic_vals, dtype=np.float64)
        ic_mean = _finite(float(np.mean(ic_arr)))
        ic_std = float(np.std(ic_arr, ddof=1))
        ic_ir = (
            _finite((ic_mean / ic_std) * math.sqrt(periods_per_year))
            if (ic_mean is not None and math.isfinite(ic_std) and ic_std > _EPS)
            else None
        )
    else:
        ic_mean = None
        ic_ir = None

    ic_hac_t = _newey_west_mean_t(ic_vals, lag=1)
    decay63 = _finite(float(np.mean(ic63_vals))) if ic63_vals else None

    # Non-overlapping EW quintile L/S portfolio & daily MTM regression vs EW-universe + SPY.
    sig_reb = sig_dev[np.asarray(reb_indices, dtype=np.int64)]
    _, net_daily, period_net, period_turns, q_rets = build_quintile_ls_daily_series(
        sig_reb,
        reb_indices,
        ret_dev,
        rebalance_step=eff_step,
        one_way_cost_bps=eff_cost_bps,
    )
    ols_net = regress_ew_and_spy(net_daily, ret_dev, spy_dev, hac_lag=eff_step)
    qspread_net_ann = _finite(float(np.mean(period_net)) * periods_per_year) if period_net else None
    qspread_hac_t = (
        ols_net.alpha_t_stat_hac
        if (ols_net.valid and ols_net.missing_reason != "collinear_factors")
        else None
    )
    turnover_ann = (
        _finite(float(np.mean(period_turns)) * periods_per_year) if period_turns else None
    )

    q_means = [float(np.mean(qr)) if qr else math.nan for qr in q_rets]
    if all(math.isfinite(v) for v in q_means):
        mono_rho = _spearman_safe(
            np.asarray([1.0, 2.0, 3.0, 4.0, 5.0], dtype=np.float64),
            np.asarray(q_means, dtype=np.float64),
            min_obs=5,
        )
    else:
        mono_rho = None

    win_3y = max(1, round(3.0 * periods_per_year))
    if len(period_net) >= win_3y:
        pn_arr = np.asarray(period_net, dtype=np.float64)
        pos_win = 0
        tot_win = len(period_net) - win_3y + 1
        for start_i in range(tot_win):
            seg = pn_arr[start_i : start_i + win_3y]
            if float(np.sum(np.log1p(np.clip(seg, -0.999999, None)))) > 0.0:
                pos_win += 1
            else:
                pass
        rolling_3y_pos_frac: float | None = _finite(float(pos_win) / float(tot_win))
    else:
        rolling_3y_pos_frac = None

    # 3 contiguous Dev sub-periods: count how many have IC > 0.
    subperiod_pos = 0
    if n_dates >= 6:
        chunks = np.array_split(np.asarray(ic_vals, dtype=np.float64), 3)
        for ch in chunks:
            if ch.size > 0 and float(np.mean(ch)) > 0.0:
                subperiod_pos += 1
            else:
                pass
    else:
        pass

    # Orthogonality & marginal-IC t against previously accepted factors.
    max_corr: float | None = None
    marginal_ic_t: float | None = None
    if accepted_signals:
        acc_names = sorted(accepted_signals.keys())
        max_abs = 0.0
        compared = 0
        acc_trunc: list[np.ndarray] = []
        for name in acc_names:
            a_mat = accepted_signals[name][idx_arr]
            if a_mat.shape != sig_dev.shape:
                continue
            else:
                pass
            acc_trunc.append(a_mat)
            mask_c = np.isfinite(sig_dev) & np.isfinite(a_mat)
            if int(np.sum(mask_c)) >= 20:
                xc = sig_dev[mask_c]
                yc = a_mat[mask_c]
                dx = xc - float(np.mean(xc))
                dy = yc - float(np.mean(yc))
                den = math.sqrt(float(np.dot(dx, dx)) * float(np.dot(dy, dy)))
                if den > _EPS:
                    compared += 1
                    c_val = abs(float(np.dot(dx, dy)) / den)
                    if c_val > max_abs:
                        max_abs = c_val
                    else:
                        pass
                else:
                    pass
            else:
                pass
        max_corr = float(max_abs) if compared > 0 else None

        if acc_trunc:
            marg_ics: list[float] = []
            for t_r in ic_date_indices:
                y_sig = sig_dev[t_r]
                f_r = fwd_h[t_r]
                ok = np.isfinite(y_sig) & np.isfinite(f_r)
                cols_a: list[np.ndarray] = []
                for a_mat in acc_trunc:
                    ok = ok & np.isfinite(a_mat[t_r])
                if int(np.sum(ok)) < max(8, len(acc_trunc) + 4):
                    continue
                else:
                    pass
                for a_mat in acc_trunc:
                    cols_a.append(a_mat[t_r, ok])
                x_mat = np.column_stack([np.ones(int(np.sum(ok)), dtype=np.float64), *cols_a])
                coef, _, _, _ = np.linalg.lstsq(x_mat, y_sig[ok], rcond=None)
                resid = y_sig[ok] - x_mat @ coef
                m_ic = _spearman_safe(resid, f_r[ok], min_obs=5)
                if m_ic is not None:
                    marg_ics.append(m_ic)
                else:
                    pass
            marginal_ic_t = _newey_west_mean_t(marg_ics, lag=1)
        else:
            pass
    else:
        pass

    median_n_ok = median_n is not None and median_n >= min_median_n
    n_dates_ok = n_dates >= PROTO_MIN_N_DATES
    ic_mean_ok = ic_mean is not None and ic_mean >= min_ic
    ic_ir_ok = ic_ir is not None and ic_ir >= PROTO_MIN_IC_IR
    ic_hac_t_ok = ic_hac_t is not None and ic_hac_t >= min_ic_hac_t
    mono_ok = mono_rho is not None and mono_rho >= PROTO_MIN_MONO_RHO
    rolling_3y_ok = (
        rolling_3y_pos_frac is not None and rolling_3y_pos_frac >= PROTO_MIN_ROLLING_3Y_POS_FRAC
    )
    qspread_hac_t_ok = qspread_hac_t is not None and qspread_hac_t >= PROTO_MIN_QSPREAD_HAC_T
    decay63_ok = decay63 is not None and ic_mean is not None and (decay63 * ic_mean > 0.0)
    subperiod_ok = subperiod_pos >= PROTO_MIN_SUBPERIOD_POS
    if not accepted_signals:
        orthogonality_ok = True
    else:
        corr_ok = True if max_corr is None else (max_corr < PROTO_MAX_CORR)
        marg_ok = marginal_ic_t is not None and marginal_ic_t >= PROTO_MIN_MARGINAL_IC_T
        orthogonality_ok = bool(corr_ok and marg_ok)

    checks = {
        "median_n_ok": bool(median_n_ok),
        "n_dates_ok": bool(n_dates_ok),
        "ic_mean_ok": bool(ic_mean_ok),
        "ic_ir_ok": bool(ic_ir_ok),
        "ic_hac_t_ok": bool(ic_hac_t_ok),
        "mono_ok": bool(mono_ok),
        "rolling_3y_ok": bool(rolling_3y_ok),
        "qspread_hac_t_ok": bool(qspread_hac_t_ok),
        "decay63_ok": bool(decay63_ok),
        "subperiod_ok": bool(subperiod_ok),
        "orthogonality_ok": bool(orthogonality_ok),
    }
    failed = tuple(k for k, ok in checks.items() if not ok)

    if not n_dates_ok or not median_n_ok:
        verdict: FactorVerdict = "insufficient_data"
    elif not failed:
        # Hard-cap invariant: Tier B survivorship_unverified can NEVER be promoted.
        verdict = "promoted" if tier == "A" else "diagnostic_pass"
    else:
        verdict = "fail"

    data_sha = _compute_data_sha(
        factor_id, tier, FACTOR_PROTOCOL_V1, "dev", d_dev, symbols, n_dates
    )
    return CsFactorEvalResult(
        factor_id=factor_id,
        protocol=FACTOR_PROTOCOL_V1,
        split="dev",
        tier=tier,
        n_dates=n_dates,
        median_n=median_n,
        ic_mean=ic_mean,
        ic_ir=ic_ir,
        ic_hac_t=ic_hac_t,
        mono_rho=mono_rho,
        qspread_net_ann=qspread_net_ann,
        qspread_hac_t=qspread_hac_t,
        turnover=turnover_ann,
        decay63=decay63,
        max_corr=max_corr,
        marginal_ic_t=marginal_ic_t,
        rolling_3y_pos_frac=rolling_3y_pos_frac,
        subperiod_pos_count=subperiod_pos,
        verdict=verdict,
        fail_reasons=failed,
        checks=checks,
        data_sha=data_sha,
        denom_basis=denom_basis,
        missing_reason=None,
        survivorship_status=surv_status,
    )
