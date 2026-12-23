"""Pure-domain dual-axis institutional constituent tiering (`tier-v1`, zero I/O).

Classifies individual US-listed constituents without magic composite scores or hard-coded dollar
cutoffs that decay with market inflation. Every cross-sectional threshold anchors to official
index eligibility floors and point-in-time S&P 500 quantiles (`<= as_of`):

1. **Scale axis (`L / M / S` + stateless `u` micro sub-band)** from 20-day mean market cap
   (`MCap20d`) with monotonic downgrade hysteresis (`L_in >= L_out >= M_in > M_out`, `0.8x`).
2. **Fundamental fragility (`FundWeak`)** from strictly point-in-time SEC EDGAR filings
   (`filed <= as_of`, consecutive 4Q TTM <= 210d stale, or 20-F FY <= 548d stale):
   - Non-financials: exact Kleene 3-valued logic over
     `[(NI_TTM <= 0 OR OpInc_TTM <= 0) AND FCF_TTM <= 0] OR (Rev_TTM <= 0.02 * MCap20d)`.
   - Financials (SIC 6000-6799, where OperatingIncomeLoss and standard CapEx are non-standard):
     `FundWeak_fin = (NI_TTM <= 0) OR (Rev_TTM <= 0.02 * MCap20d)` (evaluating NI alone when
     generic `Revenues` is absent; REITs within SIC 6798 carry an explicit `reit_ni_caveat` flag).
   - Missing SEC (`fundamentals_status == "unknown"`): market-only fallback
     `Spec_mkt = HighVol AND (Turnover20 >= SPX_P90)` where `Turnover20 = ADV20 / MCap20d`,
     explicitly flagged `data_lag_or_unknown` with `confidence = "low"`.
3. **Relative high volatility (`HighVol`)**: `Vol63 >= SPX_P90` to enter, `< SPX_P75` to exit.
4. **Priority rules**:
   - `speculative`: `FundWeak AND HighVol` (any scale).
   - `leader`: `Scale == L AND NOT FundWeak` (never downgraded by `HighVol`; attaches `high_vol`).
   - `core_mid`: all remaining classified constituents (`high_vol` or `fund_weak_low_vol` flags).
5. **Neutral theme liquidity anchor (`is_theme_anchor`, 「中军」)**: top 1-2 per theme by
   combined ordinal rank `(rank_mcap + rank_adv)` among members with `ADV20 >= $100M` and valid
   `MCap20d` (neutral across tiers so frontier themes with `leader_count == 0` still expose their
   liquidity anchor).

Strictly pure Python: zero I/O, zero pandas/numpy, zero look-ahead.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

from app.domain import edgar_facts as ef
from app.domain import momentum as mom
from app.domain import screener as scr
from app.domain import share_basis as sb
from app.domain.bars import Bar

TIER_VERSION = "tier-v1"

# Official index eligibility floors (versioned parameters, never buried in formulas).
DEFAULT_SPX_OFFICIAL_MIN = 22_700_000_000.0
DEFAULT_RUSSELL_1000_MIN = 5_800_000_000.0
DEFAULT_DOWNGRADE_BUFFER = 0.80
DEFAULT_REV_TO_MCAP_MIN = 0.02
DEFAULT_ANCHOR_MIN_ADV20 = 100_000_000.0
DEFAULT_MIN_SPX_COVERAGE_RATIO = 0.90
DEFAULT_MCAP_WINDOW = 20
DEFAULT_ADV_WINDOW = 20
DEFAULT_VOL_WINDOW = 63
DEFAULT_MAX_SEC_STALE_DAYS = scr.MAX_PIT_STALE_DAYS
DEFAULT_MAX_FOREIGN_FY_STALE_DAYS = 548
DEFAULT_MAX_BAR_LAG_DAYS = 5
DEFAULT_FOLD_WARMUP_SESSIONS = 252
FINANCIAL_SIC_MIN = 6000
FINANCIAL_SIC_MAX = 6799
REIT_SIC_CODE = 6798

SPX_SURVIVOR_BIAS_WARNING = (
    "SPX 横截面分位（P25/P75/P90）基于当前静态成分名单点时回算（≥90% 覆盖门禁），"
    "历史区间存在成分幸存者偏差（不含已剔除成分股）。"
)

TierLabel = Literal["leader", "core_mid", "speculative", "unknown"]
BaseScale = Literal["L", "M", "S"]
ScaleLabel = Literal["L", "M", "S", "u"]
TierFlag = Literal["high_vol", "fund_weak_low_vol", "data_lag_or_unknown", "reit_ni_caveat"]
FundamentalsStatus = Literal["sec_10kq", "foreign_lag", "unknown"]
FundamentalsMethod = Literal[
    "kleene_nonfin",
    "financial_ni",
    "foreign_20f",
    "market_fallback",
    "unavailable",
]
AnchorKind = Literal["institutional", "frontier_elastic"]
ConfidenceLevel = Literal["high", "medium", "low"]
BenchmarkStatus = Literal["ok", "insufficient_universe"]
SharesSource = Literal["cover_page", "diluted_q", "fmp_quarter", "valuation_snapshot", "explicit"]
Tri = Literal["true", "false", "unknown"]


@dataclass(frozen=True, slots=True)
class TierParams:
    spx_official_min: float = DEFAULT_SPX_OFFICIAL_MIN
    russell_1000_min: float = DEFAULT_RUSSELL_1000_MIN
    downgrade_buffer: float = DEFAULT_DOWNGRADE_BUFFER
    rev_to_mcap_min: float = DEFAULT_REV_TO_MCAP_MIN
    anchor_min_adv20: float = DEFAULT_ANCHOR_MIN_ADV20
    min_spx_coverage_ratio: float = DEFAULT_MIN_SPX_COVERAGE_RATIO
    mcap_window: int = DEFAULT_MCAP_WINDOW
    adv_window: int = DEFAULT_ADV_WINDOW
    vol_window: int = DEFAULT_VOL_WINDOW
    max_sec_stale_days: int = DEFAULT_MAX_SEC_STALE_DAYS
    max_foreign_fy_stale_days: int = DEFAULT_MAX_FOREIGN_FY_STALE_DAYS
    max_bar_lag_days: int = DEFAULT_MAX_BAR_LAG_DAYS


DEFAULT_TIER_PARAMS = TierParams()


@dataclass(frozen=True, slots=True)
class ScaleThresholds:
    l_in: float
    l_out: float
    m_in: float
    m_out: float
    r1000_min: float


@dataclass(frozen=True, slots=True)
class SpxCrossSectionBenchmarks:
    as_of: str | None
    status: BenchmarkStatus
    spx_total: int
    mcap_valid_count: int
    vol_valid_count: int
    turnover_valid_count: int
    mcap_coverage_ratio: float
    vol_coverage_ratio: float
    turnover_coverage_ratio: float
    spx_mcap_p25: float | None
    spx_mcap_p75: float | None
    spx_vol63_p75: float | None
    spx_vol63_p90: float | None
    spx_turnover20_p90: float | None
    survivor_bias_warning: str = SPX_SURVIVOR_BIAS_WARNING


@dataclass(frozen=True, slots=True)
class PriorTierState:
    base_scale: BaseScale | None = None
    high_vol: bool = False


@dataclass(frozen=True, slots=True)
class ConstituentMetrics:
    """Strictly point-in-time inputs for one constituent at `as_of`."""

    symbol: str
    as_of: str | None
    mcap20d: float | None
    adv20: float | None
    turnover20: float | None
    vol63_pct: float | None
    ttm_revenue: float | None = None
    ttm_net_income: float | None = None
    ttm_operating_income: float | None = None
    ttm_fcf: float | None = None
    sic: int | None = None
    is_financial: bool = False
    is_reit: bool = False
    fundamentals_status: FundamentalsStatus = "unknown"
    shares_source: SharesSource | None = None
    adr_ratio: float = 1.0
    note: str | None = None


@dataclass(frozen=True, slots=True)
class ConstituentTierResult:
    symbol: str
    as_of: str | None
    tier: TierLabel
    scale: ScaleLabel | None
    base_scale: BaseScale | None
    is_micro: bool
    flags: tuple[TierFlag, ...]
    high_vol: bool | None
    fund_weak: bool | None
    spec_mkt: bool | None
    fundamentals_status: FundamentalsStatus
    fundamentals_method: FundamentalsMethod
    confidence: ConfidenceLevel
    is_theme_anchor: bool
    mcap20d: float | None
    adv20: float | None
    turnover20: float | None
    vol63_pct: float | None
    anchor_kind: AnchorKind | None = None
    version: str = TIER_VERSION


@dataclass(frozen=True, slots=True)
class MonthlyTierStep:
    rebalance_date: str
    benchmarks: SpxCrossSectionBenchmarks
    results: dict[str, ConstituentTierResult]
    compared_count: int
    tier_changed_count: int
    scale_changed_count: int
    tier_churn_rate: float | None
    scale_churn_rate: float | None


@dataclass(frozen=True, slots=True)
class MonthlyTierReplay:
    version: str
    downgrade_buffer: float
    steps: tuple[MonthlyTierStep, ...]
    mean_tier_churn_rate: float | None
    max_tier_churn_rate: float | None
    mean_scale_churn_rate: float | None


def validate_tier_params(params: TierParams) -> None:
    if not math.isfinite(params.spx_official_min) or params.spx_official_min <= 0.0:
        raise ValueError("spx_official_min must be positive and finite")
    else:
        pass
    if not math.isfinite(params.russell_1000_min) or params.russell_1000_min <= 0.0:
        raise ValueError("russell_1000_min must be positive and finite")
    else:
        pass
    if not math.isfinite(params.downgrade_buffer) or not (0.0 < params.downgrade_buffer <= 1.0):
        raise ValueError("downgrade_buffer must lie in (0, 1]")
    else:
        pass
    if not math.isfinite(params.rev_to_mcap_min) or params.rev_to_mcap_min < 0.0:
        raise ValueError("rev_to_mcap_min must be non-negative and finite")
    else:
        pass
    if not math.isfinite(params.anchor_min_adv20) or params.anchor_min_adv20 < 0.0:
        raise ValueError("anchor_min_adv20 must be non-negative and finite")
    else:
        pass
    if not math.isfinite(params.min_spx_coverage_ratio) or not (
        0.0 < params.min_spx_coverage_ratio <= 1.0
    ):
        raise ValueError("min_spx_coverage_ratio must lie in (0, 1]")
    else:
        pass
    if params.mcap_window < 1 or params.adv_window < 1 or params.vol_window < 2:
        raise ValueError("mcap_window/adv_window must be >= 1 and vol_window >= 2")
    else:
        pass
    if params.max_bar_lag_days < 0:
        raise ValueError("max_bar_lag_days must be >= 0")
    else:
        pass


def _finite_real(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    else:
        pass
    val = float(raw)
    if math.isfinite(val):
        return val
    else:
        return None


def _finite_pos(raw: object) -> float | None:
    val = _finite_real(raw)
    if val is not None and val > 0.0:
        return val
    else:
        return None


def parse_sic_code(raw: object) -> int | None:
    """Parse a 4-digit SEC SIC integer, or `None` when absent/invalid."""
    if raw is None or isinstance(raw, bool):
        return None
    else:
        pass
    digits = "".join(ch for ch in str(raw) if ch.isdigit())
    if len(digits) == 4:
        return int(digits)
    else:
        return None


def is_financial_sic(sic: int | None) -> bool:
    return sic is not None and FINANCIAL_SIC_MIN <= sic <= FINANCIAL_SIC_MAX


def is_reit_sic(sic: int | None) -> bool:
    return sic == REIT_SIC_CODE


# --- Explicit Kleene 3-valued logic ---------------------------------------------------------


def tri_not(a: Tri) -> Tri:
    if a == "true":
        return "false"
    elif a == "false":
        return "true"
    else:
        return "unknown"


def tri_and(a: Tri, b: Tri) -> Tri:
    if a == "false" or b == "false":
        return "false"
    elif a == "true" and b == "true":
        return "true"
    else:
        return "unknown"


def tri_or(a: Tri, b: Tri) -> Tri:
    if a == "true" or b == "true":
        return "true"
    elif a == "false" and b == "false":
        return "false"
    else:
        return "unknown"


def _tri_le_zero(val: float | None) -> Tri:
    num = _finite_real(val)
    if num is None:
        return "unknown"
    elif num <= 0.0:
        return "true"
    else:
        return "false"


def evaluate_fund_weak(
    *,
    ni_ttm: float | None,
    opinc_ttm: float | None,
    fcf_ttm: float | None,
    rev_ttm: float | None,
    mcap20d: float | None,
    is_financial: bool = False,
    rev_to_mcap_min: float = DEFAULT_REV_TO_MCAP_MIN,
) -> Tri:
    """Evaluate `FundWeak` under exact Kleene 3-valued logic (non-financials) or SIC financial rule.

    Non-financials:
      `[(NI_TTM <= 0 OR OpInc_TTM <= 0) AND FCF_TTM <= 0] OR (Rev_TTM <= rev_to_mcap_min * MCap20d)`
    Financials (SIC 6000-6799):
      `(NI_TTM <= 0) OR (Rev_TTM <= rev_to_mcap_min * MCap20d)` (falls back to NI alone if Rev is
      missing, since banks frequently omit generic `Revenues` tags while reporting `NetIncomeLoss`).
    """
    rev_weak: Tri = "unknown"
    rev_num = _finite_real(rev_ttm)
    mcap_pos = _finite_pos(mcap20d)
    if rev_num is not None and mcap_pos is not None:
        rev_weak = "true" if rev_num <= rev_to_mcap_min * mcap_pos else "false"
    else:
        pass

    if is_financial:
        ni_weak = _tri_le_zero(ni_ttm)
        if ni_weak == "unknown":
            return "true" if rev_weak == "true" else "unknown"
        elif rev_weak == "unknown":
            return ni_weak
        else:
            return tri_or(ni_weak, rev_weak)
    else:
        pass

    ni_weak = _tri_le_zero(ni_ttm)
    op_weak = _tri_le_zero(opinc_ttm)
    fcf_weak = _tri_le_zero(fcf_ttm)
    earnings_and_cash = tri_and(tri_or(ni_weak, op_weak), fcf_weak)
    return tri_or(earnings_and_cash, rev_weak)


# --- Cross-sectional quantiles & bar metrics ------------------------------------------------


def quantile_linear(values: Sequence[float], q: float) -> float | None:
    """R-7 / numpy type-7 linear-interpolation quantile for `q in [0, 1]`."""
    if not math.isfinite(q) or q < 0.0 or q > 1.0:
        raise ValueError("q must lie in [0, 1]")
    else:
        pass
    clean = sorted(v for v in values if _finite_real(v) is not None)
    n = len(clean)
    if n == 0:
        return None
    elif n == 1:
        return clean[0]
    else:
        pass
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return clean[lo]
    else:
        frac = pos - lo
        return clean[lo] + frac * (clean[hi] - clean[lo])


def _slice_bars_le(bars: Sequence[Bar], as_of: str | None) -> list[Bar]:
    """Chronologically sort, deduplicate by date (keeping last entry), and cut `<= as_of`."""
    if not bars:
        return []
    else:
        pass
    by_day: dict[str, Bar] = {}
    for bar in sorted(bars, key=lambda b: b.date):
        by_day[bar.date[:10]] = bar
    ordered = [by_day[d] for d in sorted(by_day)]
    if as_of is None:
        return ordered
    else:
        pass
    cutoff = as_of[:10]
    dates = [b.date[:10] for b in ordered]
    pos = bisect_right(dates, cutoff)
    return ordered[:pos]


def _bars_are_fresh(bars_le: Sequence[Bar], as_of: str | None, max_bar_lag_days: int) -> bool:
    """True when `bars_le` ends within `max_bar_lag_days` calendar days of `as_of`."""
    if not bars_le:
        return False
    else:
        pass
    if as_of is None:
        return True
    else:
        pass
    latest_dt = ef._parse_iso(bars_le[-1].date[:10])
    target_dt = ef._parse_iso(as_of[:10])
    if latest_dt is None or target_dt is None:
        return False
    else:
        return 0 <= (target_dt - latest_dt).days <= max_bar_lag_days


def _compute_mcap20d_from_sliced(
    seg_all: Sequence[Bar],
    adj_shares: float | None,
    *,
    as_of: str | None = None,
    adr_ratio: float = 1.0,
    window: int = DEFAULT_MCAP_WINDOW,
    max_bar_lag_days: int = DEFAULT_MAX_BAR_LAG_DAYS,
    bars_already_fresh: bool = False,
) -> float | None:
    if window < 1:
        raise ValueError("window must be >= 1")
    else:
        pass
    shares_ok = _finite_pos(adj_shares)
    ratio_ok = _finite_pos(adr_ratio)
    if shares_ok is None or ratio_ok is None:
        return None
    else:
        pass
    if len(seg_all) < window or (
        not bars_already_fresh and not _bars_are_fresh(seg_all, as_of, max_bar_lag_days)
    ):
        return None
    else:
        pass
    recent = seg_all[-window:]
    closes: list[float] = []
    for bar in recent:
        c = _finite_pos(bar.close)
        if c is None:
            return None
        else:
            closes.append(c)
    avg_close = math.fsum(closes) / window
    mcap = avg_close * (shares_ok / ratio_ok)
    if math.isfinite(mcap) and mcap > 0.0:
        return mcap
    else:
        return None


def compute_mcap20d(
    bars: Sequence[Bar],
    adj_shares: float | None,
    *,
    as_of: str | None = None,
    adr_ratio: float = 1.0,
    window: int = DEFAULT_MCAP_WINDOW,
    max_bar_lag_days: int = DEFAULT_MAX_BAR_LAG_DAYS,
) -> float | None:
    """Trailing `window`-session mean market cap: `mean(close[-window:]) * shares / adr_ratio`.

    Fail-closed when fewer than `window` valid positive closes exist, bars are stale relative to
    `as_of` (`> max_bar_lag_days`), or shares/ADR ratio invalid.
    """
    if window < 1:
        raise ValueError("window must be >= 1")
    else:
        pass
    shares_ok = _finite_pos(adj_shares)
    ratio_ok = _finite_pos(adr_ratio)
    if shares_ok is None or ratio_ok is None:
        return None
    else:
        pass
    seg_all = _slice_bars_le(bars, as_of)
    return _compute_mcap20d_from_sliced(
        seg_all,
        shares_ok,
        as_of=as_of,
        adr_ratio=ratio_ok,
        window=window,
        max_bar_lag_days=max_bar_lag_days,
    )


def _compute_adv20_from_sliced(
    seg_all: Sequence[Bar],
    *,
    as_of: str | None = None,
    window: int = DEFAULT_ADV_WINDOW,
    max_bar_lag_days: int = DEFAULT_MAX_BAR_LAG_DAYS,
    bars_already_fresh: bool = False,
) -> float | None:
    if window < 1:
        raise ValueError("window must be >= 1")
    else:
        pass
    if len(seg_all) < window or (
        not bars_already_fresh and not _bars_are_fresh(seg_all, as_of, max_bar_lag_days)
    ):
        return None
    else:
        pass
    recent = seg_all[-window:]
    dvs: list[float] = []
    for bar in recent:
        c = _finite_pos(bar.close)
        v = _finite_pos(bar.volume)
        if c is None or v is None:
            return None
        else:
            dv = c * v
            if not math.isfinite(dv) or dv <= 0.0:
                return None
            else:
                dvs.append(dv)
    adv = math.fsum(dvs) / window
    if math.isfinite(adv) and adv > 0.0:
        return adv
    else:
        return None


def compute_adv20(
    bars: Sequence[Bar],
    *,
    as_of: str | None = None,
    window: int = DEFAULT_ADV_WINDOW,
    max_bar_lag_days: int = DEFAULT_MAX_BAR_LAG_DAYS,
) -> float | None:
    """Trailing `window`-session mean dollar volume `mean(close * volume)` in USD/day."""
    if window < 1:
        raise ValueError("window must be >= 1")
    else:
        pass
    seg_all = _slice_bars_le(bars, as_of)
    return _compute_adv20_from_sliced(
        seg_all,
        as_of=as_of,
        window=window,
        max_bar_lag_days=max_bar_lag_days,
    )


def _extract_20f_fy_metrics(
    facts_pit: Sequence[ef.FinancialFact],
    target_dt: date,
    *,
    max_stale_days: int,
    is_financial: bool = False,
) -> tuple[float | None, float | None, float | None, float | None, bool]:
    """Extract latest point-in-time annual FY revenue/NI/OpInc/FCF from SEC `20-F` filings.

    Returns `(rev_fy, ni_fy, opinc_fy, fcf_fy, has_fresh_20f)`. Strictly ignores facts with
    `filed > as_of` (caller already sliced `facts_pit`) or `end_date > target_dt`.
    """
    fy_facts: list[tuple[ef.FinancialFact, date, date]] = []
    for fact in facts_pit:
        if fact.form not in ef.IFRS_20F_FORMS or fact.unit != "USD":
            continue
        else:
            pass
        if not math.isfinite(fact.value):
            continue
        else:
            pass
        s_dt = ef._parse_iso(fact.start_date)
        e_dt = ef._parse_iso(fact.end_date)
        if s_dt is None or e_dt is None or e_dt < s_dt or e_dt > target_dt:
            continue
        else:
            pass
        days = (e_dt - s_dt).days + 1
        if not (ef.FY_DAYS_MIN <= days <= ef.FY_DAYS_MAX):
            continue
        else:
            pass
        if (target_dt - e_dt).days > max_stale_days:
            continue
        else:
            pass
        fy_facts.append((fact, s_dt, e_dt))

    if not fy_facts:
        return None, None, None, None, False
    else:
        pass

    latest_end = max(e_dt for _, _, e_dt in fy_facts)

    def _pick(concepts: Sequence[str]) -> float | None:
        for concept in concepts:
            cands = [
                fact
                for fact, _, e_dt in fy_facts
                if fact.concept == concept and abs((e_dt - latest_end).days) <= 10
            ]
            if cands:
                cands.sort(key=lambda f: (f.filed, f.accn))
                return float(cands[-1].value)
            else:
                pass
        return None

    rev_concepts = (
        (*ef.FINANCIAL_REVENUE_CONCEPTS, *ef.REVENUE_CONCEPTS)
        if is_financial
        else ef.REVENUE_CONCEPTS
    )
    rev = _pick(rev_concepts)
    ni = _pick(ef.NET_INCOME_CONCEPTS)
    opinc = _pick(ef.OPERATING_INCOME_CONCEPTS)
    ocf = _pick(ef.OCF_CONCEPTS)
    capex = _pick(ef.CAPEX_CONCEPTS)
    if ocf is not None and capex is not None:
        fcf: float | None = ocf - abs(capex)
    else:
        fcf = None
    has_any = any(v is not None for v in (rev, ni, opinc, fcf))
    return rev, ni, opinc, fcf, has_any


def extract_constituent_metrics(
    symbol: str,
    bars: Sequence[Bar],
    *,
    as_of: str,
    inputs: scr.SymbolFundamentalInputs | None = None,
    share_basis: sb.ShareBasisReport | None = None,
    explicit_shares: float | None = None,
    adr_ratio: float = 1.0,
    params: TierParams = DEFAULT_TIER_PARAMS,
) -> ConstituentMetrics:
    """Resolve strictly point-in-time `ConstituentMetrics` for `symbol` as of `as_of`.

    - Truncates bars `<= as_of` and SEC facts `filed <= as_of` BEFORE computing any rolling or
      TTM metric so future bars/filings never leak.
    - Prefers cover-page `EntityCommonStockSharesOutstanding` (split-aligned via `share_basis`),
      falling back to diluted quarterly shares, then legacy FMP/valuation snapshot (when provided),
      or `explicit_shares` (e.g. ADR ordinary shares with `adr_ratio`).
    """
    validate_tier_params(params)
    cutoff = as_of[:10]
    target_dt = date.fromisoformat(cutoff)
    bars_le = _slice_bars_le(bars, cutoff)
    bars_fresh = _bars_are_fresh(bars_le, cutoff, params.max_bar_lag_days)
    adv20 = (
        _compute_adv20_from_sliced(
            bars_le,
            as_of=cutoff,
            window=params.adv_window,
            max_bar_lag_days=params.max_bar_lag_days,
            bars_already_fresh=True,
        )
        if bars_fresh
        else None
    )
    vol63_pct = mom.ann_vol_63d(bars_le, window=params.vol_window) if bars_fresh else None

    sub = inputs.edgar_submission if inputs is not None else None
    sic = parse_sic_code(sub.get("sic")) if sub is not None else None
    fin_flag = is_financial_sic(sic)
    reit_flag = is_reit_sic(sic)

    facts_all = inputs.financial_facts if inputs is not None else ()
    facts_pit = [f for f in facts_all if f.filed <= cutoff]
    # Infer split-basis unit alignment from full filing history so pre-split shares match
    # retroactively split-adjusted `daily_bars` (`(P_raw / k) * (S_old * k) == P_raw * S_old`),
    # while all fundamentals & share selections strictly consume `facts_pit` (`filed <= as_of`).
    basis = (
        share_basis
        if share_basis is not None
        else sb.infer_share_basis(facts_all, latest_bar_date=cutoff)
    )

    ttm_rev: float | None = None
    ttm_ni: float | None = None
    ttm_opinc: float | None = None
    ttm_fcf: float | None = None
    fund_status: FundamentalsStatus = "unknown"
    adj_shares: float | None = None
    shares_source: SharesSource | None = None
    note: str | None = None

    if facts_pit:
        bundle = ef.facts_to_valuation_fundamentals(
            facts_pit,
            as_of=cutoff,
            submission=sub,
            share_basis=basis,
            include_balance=False,
            include_op_da=True,
            include_cost_gp=False,
            include_da=False,
        )
        inc_q = bundle.fundamentals.get("income_quarter") or ()
        cf_q = bundle.fundamentals.get("cashflow_quarter") or ()

        ttm_rev = scr._sec_ttm_flow(inc_q, target_dt, "revenue")
        ttm_ni = scr._sec_ttm_flow(inc_q, target_dt, "netIncome")
        ttm_opinc = scr._sec_ttm_flow(inc_q, target_dt, "operatingIncome")
        ttm_fcf = scr._sec_ttm_flow(cf_q, target_dt, "freeCashFlow")
        if any(v is not None for v in (ttm_rev, ttm_ni, ttm_opinc, ttm_fcf)):
            fund_status = "sec_10kq"
        else:
            pass

        if basis.status != "conflict":
            cover = scr._cover_page_shares_pit(facts_pit, target_dt, basis)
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
            if cover is not None and jump_cutoff is not None and cover[2] <= jump_cutoff:
                cover = None
            else:
                pass

            q_shares: float | None = None
            q_stale: int | None = None
            if inc_q:
                latest_inc = inc_q[-1]
                inc_day_str = str(latest_inc.get("date") or "")[:10]
                inc_dt = ef._parse_iso(inc_day_str)
                inc_shares_filed = str(latest_inc.get("sharesFiled") or "") or None
                if (
                    inc_dt is not None
                    and inc_dt <= target_dt
                    and (target_dt - inc_dt).days <= params.max_sec_stale_days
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
                adj_shares = cover[0]
                shares_source = "cover_page"
            elif q_shares is not None:
                adj_shares = q_shares
                shares_source = "diluted_q"
            else:
                pass
        else:
            pass

        # Fallback to 20-F annual figures when 10-K/10-Q quarterly TTM is absent.
        if fund_status == "unknown":
            rev_fy, ni_fy, op_fy, fcf_fy, has_20f = _extract_20f_fy_metrics(
                facts_pit,
                target_dt,
                max_stale_days=params.max_foreign_fy_stale_days,
                is_financial=fin_flag,
            )
            if has_20f:
                ttm_rev = rev_fy
                ttm_ni = ni_fy
                ttm_opinc = op_fy
                ttm_fcf = fcf_fy
                fund_status = "foreign_lag"
                note = "20-F annual lag"
            else:
                pass
        else:
            pass
    else:
        pass

    # Explicit share count fallback (e.g. ADR ordinary shares with `adr_ratio`).
    if adj_shares is None and explicit_shares is not None:
        exp_ok = _finite_pos(explicit_shares)
        if exp_ok is not None:
            adj_shares = exp_ok
            shares_source = "explicit"
        else:
            pass
    else:
        pass

    # Compute 20-day mean market cap; for ADR explicit shares apply `adr_ratio`.
    eff_ratio = adr_ratio if shares_source == "explicit" else 1.0
    mcap20d = (
        _compute_mcap20d_from_sliced(
            bars_le,
            adj_shares,
            as_of=cutoff,
            adr_ratio=eff_ratio,
            window=params.mcap_window,
            max_bar_lag_days=params.max_bar_lag_days,
            bars_already_fresh=True,
        )
        if bars_fresh
        else None
    )

    # Optional Tier-2 / Tier-3 PIT share fallback when SEC shares are missing.
    if mcap20d is None and bars_fresh and inputs is not None and bars_le:
        pit = scr.resolve_pit_metrics(
            target_date=cutoff,
            close_at_date=bars_le[-1].close,
            bars_le_date=bars_le,
            inputs=inputs,
            share_basis=basis,
        )
        if pit.market_cap is not None and bars_le[-1].close > 0.0:
            implied_shares = pit.market_cap / bars_le[-1].close
            mcap20d = _compute_mcap20d_from_sliced(
                bars_le,
                implied_shares,
                as_of=cutoff,
                adr_ratio=1.0,
                window=params.mcap_window,
                max_bar_lag_days=params.max_bar_lag_days,
                bars_already_fresh=True,
            )
            if mcap20d is not None:
                if pit.mcap_source == "fmp_quarter":
                    shares_source = "fmp_quarter"
                elif pit.mcap_source == "valuation_snapshot":
                    shares_source = "valuation_snapshot"
                else:
                    shares_source = "diluted_q"
            else:
                pass
        else:
            pass
    else:
        pass

    if adv20 is not None and mcap20d is not None and mcap20d > 0.0:
        turnover20: float | None = adv20 / mcap20d
        if not math.isfinite(turnover20) or turnover20 < 0.0:
            turnover20 = None
        else:
            pass
    else:
        turnover20 = None

    if not bars_fresh and bars_le and note is None:
        note = "stale_bars"
    else:
        pass

    return ConstituentMetrics(
        symbol=symbol,
        as_of=bars_le[-1].date if bars_le else None,
        mcap20d=mcap20d,
        adv20=adv20,
        turnover20=turnover20,
        vol63_pct=vol63_pct,
        ttm_revenue=ttm_rev,
        ttm_net_income=ttm_ni,
        ttm_operating_income=ttm_opinc,
        ttm_fcf=ttm_fcf,
        sic=sic,
        is_financial=fin_flag,
        is_reit=reit_flag,
        fundamentals_status=fund_status,
        shares_source=shares_source,
        adr_ratio=eff_ratio,
        note=note,
    )


# --- SPX cross-sectional benchmarks & classification ----------------------------------------


def compute_spx_benchmarks(
    metrics_by_symbol: Mapping[str, ConstituentMetrics],
    spx_symbols: Sequence[str],
    *,
    as_of: str | None = None,
    params: TierParams = DEFAULT_TIER_PARAMS,
) -> SpxCrossSectionBenchmarks:
    """Compute point-in-time SPX cross-sectional thresholds with a `>= 90%` coverage gate."""
    validate_tier_params(params)
    unique_spx = list(dict.fromkeys(spx_symbols))
    total = len(unique_spx)
    if total == 0:
        return SpxCrossSectionBenchmarks(
            as_of=as_of,
            status="insufficient_universe",
            spx_total=0,
            mcap_valid_count=0,
            vol_valid_count=0,
            turnover_valid_count=0,
            mcap_coverage_ratio=0.0,
            vol_coverage_ratio=0.0,
            turnover_coverage_ratio=0.0,
            spx_mcap_p25=None,
            spx_mcap_p75=None,
            spx_vol63_p75=None,
            spx_vol63_p90=None,
            spx_turnover20_p90=None,
        )
    else:
        pass

    mcaps: list[float] = []
    vols: list[float] = []
    turnovers: list[float] = []
    for sym in unique_spx:
        item = metrics_by_symbol.get(sym)
        if item is None:
            continue
        else:
            pass
        if _finite_pos(item.mcap20d) is not None:
            mcaps.append(float(item.mcap20d))  # type: ignore[arg-type]
        else:
            pass
        if _finite_pos(item.vol63_pct) is not None:
            vols.append(float(item.vol63_pct))  # type: ignore[arg-type]
        else:
            pass
        if _finite_pos(item.turnover20) is not None:
            turnovers.append(float(item.turnover20))  # type: ignore[arg-type]
        else:
            pass

    mcap_cov = len(mcaps) / total
    vol_cov = len(vols) / total
    turn_cov = len(turnovers) / total
    gate = params.min_spx_coverage_ratio
    all_pass = mcap_cov >= gate and vol_cov >= gate and turn_cov >= gate

    if not all_pass:
        return SpxCrossSectionBenchmarks(
            as_of=as_of,
            status="insufficient_universe",
            spx_total=total,
            mcap_valid_count=len(mcaps),
            vol_valid_count=len(vols),
            turnover_valid_count=len(turnovers),
            mcap_coverage_ratio=round(mcap_cov, 4),
            vol_coverage_ratio=round(vol_cov, 4),
            turnover_coverage_ratio=round(turn_cov, 4),
            spx_mcap_p25=None,
            spx_mcap_p75=None,
            spx_vol63_p75=None,
            spx_vol63_p90=None,
            spx_turnover20_p90=None,
        )
    else:
        pass

    return SpxCrossSectionBenchmarks(
        as_of=as_of,
        status="ok",
        spx_total=total,
        mcap_valid_count=len(mcaps),
        vol_valid_count=len(vols),
        turnover_valid_count=len(turnovers),
        mcap_coverage_ratio=round(mcap_cov, 4),
        vol_coverage_ratio=round(vol_cov, 4),
        turnover_coverage_ratio=round(turn_cov, 4),
        spx_mcap_p25=quantile_linear(mcaps, 0.25),
        spx_mcap_p75=quantile_linear(mcaps, 0.75),
        spx_vol63_p75=quantile_linear(vols, 0.75),
        spx_vol63_p90=quantile_linear(vols, 0.90),
        spx_turnover20_p90=quantile_linear(turnovers, 0.90),
    )


def resolve_scale_thresholds(
    benchmarks: SpxCrossSectionBenchmarks,
    params: TierParams = DEFAULT_TIER_PARAMS,
) -> ScaleThresholds | None:
    """Compute monotonically clamped scale thresholds: `l_in >= l_out >= m_in > m_out`."""
    validate_tier_params(params)
    if (
        benchmarks.status != "ok"
        or benchmarks.spx_mcap_p25 is None
        or benchmarks.spx_mcap_p75 is None
    ):
        return None
    else:
        pass
    m_in = max(params.spx_official_min, benchmarks.spx_mcap_p25)
    l_in = max(benchmarks.spx_mcap_p75, m_in)
    m_out = params.downgrade_buffer * m_in
    l_out = max(params.downgrade_buffer * l_in, m_in)
    return ScaleThresholds(
        l_in=l_in,
        l_out=l_out,
        m_in=m_in,
        m_out=m_out,
        r1000_min=params.russell_1000_min,
    )


def _classify_base_scale(
    mcap20d: float,
    thresholds: ScaleThresholds,
    prev_scale: BaseScale | None,
) -> BaseScale:
    """Monotonic hysteresis transition on `base_scale in {'L', 'M', 'S'}` (allows direct L -> S)."""
    if mcap20d >= thresholds.l_in or (prev_scale == "L" and mcap20d >= thresholds.l_out):
        return "L"
    elif mcap20d >= thresholds.m_in or (prev_scale in {"L", "M"} and mcap20d >= thresholds.m_out):
        return "M"
    else:
        return "S"


def _classify_high_vol(
    vol63_pct: float,
    benchmarks: SpxCrossSectionBenchmarks,
    prev_high_vol: bool,
) -> bool | None:
    if benchmarks.spx_vol63_p90 is None or benchmarks.spx_vol63_p75 is None:
        return None
    else:
        pass
    enter = benchmarks.spx_vol63_p90
    exit_thresh = min(benchmarks.spx_vol63_p75, enter)
    if prev_high_vol:
        return vol63_pct >= exit_thresh
    else:
        return vol63_pct >= enter


def classify_constituent(
    metrics: ConstituentMetrics,
    benchmarks: SpxCrossSectionBenchmarks,
    *,
    prior: PriorTierState | None = None,
    params: TierParams = DEFAULT_TIER_PARAMS,
) -> ConstituentTierResult:
    """Classify one constituent deterministically under `tier-v1`."""
    validate_tier_params(params)
    thresholds = resolve_scale_thresholds(benchmarks, params)

    if (
        thresholds is None
        or _finite_pos(metrics.mcap20d) is None
        or _finite_pos(metrics.vol63_pct) is None
    ):
        base_flags: tuple[TierFlag, ...] = (
            ("data_lag_or_unknown",) if metrics.fundamentals_status != "sec_10kq" else ()
        )
        return ConstituentTierResult(
            symbol=metrics.symbol,
            as_of=metrics.as_of or benchmarks.as_of,
            tier="unknown",
            scale=None,
            base_scale=None,
            is_micro=False,
            flags=base_flags,
            high_vol=None,
            fund_weak=None,
            spec_mkt=None,
            fundamentals_status=metrics.fundamentals_status,
            fundamentals_method="unavailable",
            confidence="low",
            is_theme_anchor=False,
            mcap20d=metrics.mcap20d,
            adv20=metrics.adv20,
            turnover20=metrics.turnover20,
            vol63_pct=metrics.vol63_pct,
        )
    else:
        pass

    assert metrics.mcap20d is not None and metrics.vol63_pct is not None
    prev_scale = prior.base_scale if prior is not None else None
    prev_hv = prior.high_vol if prior is not None else False
    base_scale = _classify_base_scale(metrics.mcap20d, thresholds, prev_scale)
    is_micro = base_scale == "S" and metrics.mcap20d < thresholds.r1000_min
    scale_label: ScaleLabel = "u" if is_micro else base_scale

    high_vol = _classify_high_vol(metrics.vol63_pct, benchmarks, prev_hv)
    assert high_vol is not None

    flags: list[TierFlag] = []
    if metrics.is_reit:
        flags.append("reit_ni_caveat")
    else:
        pass

    # Evaluate fundamental fragility according to filing availability and SIC branch.
    fund_weak_tri: Tri = "unknown"
    method: FundamentalsMethod = "unavailable"
    effective_status: FundamentalsStatus = metrics.fundamentals_status

    if metrics.fundamentals_status in {"sec_10kq", "foreign_lag"}:
        fund_weak_tri = evaluate_fund_weak(
            ni_ttm=metrics.ttm_net_income,
            opinc_ttm=metrics.ttm_operating_income,
            fcf_ttm=metrics.ttm_fcf,
            rev_ttm=metrics.ttm_revenue,
            mcap20d=metrics.mcap20d,
            is_financial=metrics.is_financial,
            rev_to_mcap_min=params.rev_to_mcap_min,
        )
        if fund_weak_tri != "unknown":
            if metrics.fundamentals_status == "foreign_lag":
                method = "foreign_20f"
            elif metrics.is_financial:
                method = "financial_ni"
            else:
                method = "kleene_nonfin"
        else:
            effective_status = "unknown"
    else:
        pass

    spec_mkt: bool | None = None
    fund_weak_bool: bool | None = None
    confidence: ConfidenceLevel = "high"

    if fund_weak_tri != "unknown":
        fund_weak_bool = fund_weak_tri == "true"
        if effective_status == "foreign_lag":
            flags.append("data_lag_or_unknown")
            confidence = "medium"
        else:
            confidence = "high"
    else:
        # Unknown fundamentals -> market fallback: Spec_mkt = HighVol AND Turnover20 >= SPX_P90.
        flags.append("data_lag_or_unknown")
        confidence = "low"
        if (
            _finite_pos(metrics.turnover20) is not None
            and benchmarks.spx_turnover20_p90 is not None
        ):
            spec_mkt = high_vol and (metrics.turnover20 >= benchmarks.spx_turnover20_p90)  # type: ignore[operator]
            fund_weak_bool = spec_mkt
            method = "market_fallback"
        else:
            return ConstituentTierResult(
                symbol=metrics.symbol,
                as_of=metrics.as_of or benchmarks.as_of,
                tier="unknown",
                scale=scale_label,
                base_scale=base_scale,
                is_micro=is_micro,
                flags=tuple(flags),
                high_vol=high_vol,
                fund_weak=None,
                spec_mkt=None,
                fundamentals_status="unknown",
                fundamentals_method="unavailable",
                confidence="low",
                is_theme_anchor=False,
                mcap20d=metrics.mcap20d,
                adv20=metrics.adv20,
                turnover20=metrics.turnover20,
                vol63_pct=metrics.vol63_pct,
            )

    assert fund_weak_bool is not None

    # Sequential priority classification (zero magic scores).
    if fund_weak_bool and high_vol:
        tier: TierLabel = "speculative"
    elif base_scale == "L" and not fund_weak_bool:
        tier = "leader"
        if high_vol:
            flags.append("high_vol")
        else:
            pass
    else:
        tier = "core_mid"
        if high_vol:
            flags.append("high_vol")
        else:
            pass
        if fund_weak_bool and not high_vol:
            flags.append("fund_weak_low_vol")
        else:
            pass

    return ConstituentTierResult(
        symbol=metrics.symbol,
        as_of=metrics.as_of or benchmarks.as_of,
        tier=tier,
        scale=scale_label,
        base_scale=base_scale,
        is_micro=is_micro,
        flags=tuple(dict.fromkeys(flags)),
        high_vol=high_vol,
        fund_weak=fund_weak_bool,
        spec_mkt=spec_mkt,
        fundamentals_status=effective_status,
        fundamentals_method=method,
        confidence=confidence,
        is_theme_anchor=False,
        mcap20d=metrics.mcap20d,
        adv20=metrics.adv20,
        turnover20=metrics.turnover20,
        vol63_pct=metrics.vol63_pct,
    )


def assign_theme_anchors(
    results: Sequence[ConstituentTierResult],
    *,
    params: TierParams = DEFAULT_TIER_PARAMS,
) -> dict[str, ConstituentTierResult]:
    """Attach strict within-theme liquidity anchors (`is_theme_anchor` & `anchor_kind`).

    - Cap: `k = 1` when `len(results) <= 6`, else `k = 2` (and `0` when fewer than 2 members).
    - Institutional eligibility: `tier != "speculative"`, `fund_weak is not True`,
      `mcap20d > 0`, and `adv20 >= params.anchor_min_adv20`.
    - Relative materiality floor among institutional-eligible members:
      `mcap20d >= 0.25 * max_mcap` AND `adv20 >= max(params.anchor_min_adv20, 0.15 * max_adv)`.
      Top `k` by `(rank_mcap + rank_adv, -mcap20d, -adv20, symbol)` receive
      `is_theme_anchor=True, anchor_kind="institutional"`.
    - Frontier fallback: ONLY when `institutional_eligible` is empty, top 1 liquid member
      (`mcap20d > 0` and `adv20 >= params.anchor_min_adv20`) receives
      `is_theme_anchor=False, anchor_kind="frontier_elastic"`.
    """
    validate_tier_params(params)
    by_sym = {r.symbol: replace(r, is_theme_anchor=False, anchor_kind=None) for r in results}
    if len(by_sym) < 2:
        return by_sym
    else:
        pass

    liquid = [
        r
        for r in by_sym.values()
        if _finite_pos(r.mcap20d) is not None
        and _finite_real(r.adv20) is not None
        and float(r.adv20) >= params.anchor_min_adv20  # type: ignore[arg-type]
    ]
    if not liquid:
        return by_sym
    else:
        pass

    institutional_eligible = [
        r for r in liquid if r.tier != "speculative" and r.fund_weak is not True
    ]

    if institutional_eligible:
        max_mcap = max(float(r.mcap20d) for r in institutional_eligible)  # type: ignore[arg-type]
        max_adv = max(float(r.adv20) for r in institutional_eligible)  # type: ignore[arg-type]
        adv_floor = max(params.anchor_min_adv20, 0.15 * max_adv)
        material_inst = [
            r
            for r in institutional_eligible
            if float(r.mcap20d) >= 0.25 * max_mcap  # type: ignore[arg-type]
            and float(r.adv20) >= adv_floor  # type: ignore[arg-type]
        ]
        if not material_inst:
            return by_sym
        else:
            pass
        by_mcap = sorted(
            material_inst,
            key=lambda r: (-float(r.mcap20d), -float(r.adv20), r.symbol),  # type: ignore[arg-type]
        )
        by_adv = sorted(
            material_inst,
            key=lambda r: (-float(r.adv20), -float(r.mcap20d), r.symbol),  # type: ignore[arg-type]
        )
        mcap_rank = {r.symbol: idx + 1 for idx, r in enumerate(by_mcap)}
        adv_rank = {r.symbol: idx + 1 for idx, r in enumerate(by_adv)}
        ranked = sorted(
            material_inst,
            key=lambda r: (
                mcap_rank[r.symbol] + adv_rank[r.symbol],
                -float(r.mcap20d),  # type: ignore[arg-type]
                -float(r.adv20),  # type: ignore[arg-type]
                r.symbol,
            ),
        )
        anchor_cap = 1 if len(by_sym) <= 6 else 2
        for item in ranked[:anchor_cap]:
            by_sym[item.symbol] = replace(
                by_sym[item.symbol],
                is_theme_anchor=True,
                anchor_kind="institutional",
            )
        return by_sym
    else:
        by_mcap_f = sorted(
            liquid,
            key=lambda r: (-float(r.mcap20d), -float(r.adv20), r.symbol),  # type: ignore[arg-type]
        )
        by_adv_f = sorted(
            liquid,
            key=lambda r: (-float(r.adv20), -float(r.mcap20d), r.symbol),  # type: ignore[arg-type]
        )
        mcap_rank_f = {r.symbol: idx + 1 for idx, r in enumerate(by_mcap_f)}
        adv_rank_f = {r.symbol: idx + 1 for idx, r in enumerate(by_adv_f)}
        ranked_f = sorted(
            liquid,
            key=lambda r: (
                mcap_rank_f[r.symbol] + adv_rank_f[r.symbol],
                -float(r.mcap20d),  # type: ignore[arg-type]
                -float(r.adv20),  # type: ignore[arg-type]
                r.symbol,
            ),
        )
        top_elastic = ranked_f[0]
        by_sym[top_elastic.symbol] = replace(
            by_sym[top_elastic.symbol],
            is_theme_anchor=False,
            anchor_kind="frontier_elastic",
        )
        return by_sym


# --- Monthly rebalance calendar & hysteresis replay -----------------------------------------


def first_trading_days_by_month(sessions: Sequence[str]) -> tuple[str, ...]:
    """Return the first trading session of each calendar month in ascending chronological order."""
    seen_months: set[str] = set()
    out: list[str] = []
    for raw in sorted(dict.fromkeys(s[:10] for s in sessions if len(s) >= 10)):
        ym = raw[:7]
        if ym not in seen_months:
            seen_months.add(ym)
            out.append(raw)
        else:
            pass
    return tuple(out)


def replay_monthly_tiers(
    rebalance_dates: Sequence[str],
    metrics_by_date: Mapping[str, Mapping[str, ConstituentMetrics]],
    spx_symbols: Sequence[str],
    *,
    target_symbols: Sequence[str] | None = None,
    params: TierParams = DEFAULT_TIER_PARAMS,
) -> MonthlyTierReplay:
    """Run a strictly causal month-by-month `tier-v1` fold with hysteresis state propagation.

    Cold start uses entry thresholds only (`prior=None`). On each subsequent rebalance date, each
    symbol's `PriorTierState` carries forward its previous `(base_scale, high_vol)` and monthly
    tier/scale churn is computed over symbols classified on both consecutive dates.
    """
    validate_tier_params(params)
    ordered_dates = sorted(dict.fromkeys(d[:10] for d in rebalance_dates if len(d) >= 10))
    eval_symbols = list(dict.fromkeys(spx_symbols if target_symbols is None else target_symbols))

    prior_state: dict[str, PriorTierState] = {}
    prev_results: dict[str, ConstituentTierResult] | None = None
    prev_step_ok = False
    steps: list[MonthlyTierStep] = []
    tier_churns: list[float] = []
    scale_churns: list[float] = []

    for rdate in ordered_dates:
        day_metrics = metrics_by_date.get(rdate) or {}
        benchmarks = compute_spx_benchmarks(
            day_metrics,
            spx_symbols,
            as_of=rdate,
            params=params,
        )
        day_results: dict[str, ConstituentTierResult] = {}
        next_prior: dict[str, PriorTierState] = {}
        for sym in eval_symbols:
            m = day_metrics.get(sym)
            if m is None:
                if sym in prior_state:
                    next_prior[sym] = prior_state[sym]
                else:
                    pass
                continue
            else:
                pass
            res = classify_constituent(
                m,
                benchmarks,
                prior=prior_state.get(sym),
                params=params,
            )
            day_results[sym] = res
            if res.base_scale is not None and res.high_vol is not None:
                next_prior[sym] = PriorTierState(base_scale=res.base_scale, high_vol=res.high_vol)
            elif sym in prior_state:
                next_prior[sym] = prior_state[sym]
            else:
                pass

        compared = 0
        tier_changed = 0
        scale_changed = 0
        tier_churn: float | None = None
        scale_churn: float | None = None
        if prev_results is not None and prev_step_ok and benchmarks.status == "ok":
            for sym, cur in day_results.items():
                old = prev_results.get(sym)
                if old is None or old.tier == "unknown" or cur.tier == "unknown":
                    continue
                else:
                    pass
                compared += 1
                if cur.tier != old.tier:
                    tier_changed += 1
                else:
                    pass
                if cur.base_scale != old.base_scale:
                    scale_changed += 1
                else:
                    pass
            if compared > 0:
                tier_churn = tier_changed / compared
                scale_churn = scale_changed / compared
                tier_churns.append(tier_churn)
                scale_churns.append(scale_churn)
            else:
                pass
        else:
            pass

        steps.append(
            MonthlyTierStep(
                rebalance_date=rdate,
                benchmarks=benchmarks,
                results=day_results,
                compared_count=compared,
                tier_changed_count=tier_changed,
                scale_changed_count=scale_changed,
                tier_churn_rate=round(tier_churn, 4) if tier_churn is not None else None,
                scale_churn_rate=round(scale_churn, 4) if scale_churn is not None else None,
            )
        )
        prior_state = next_prior
        prev_step_ok = benchmarks.status == "ok"
        prev_results = day_results if prev_step_ok else None

    mean_tc = round(math.fsum(tier_churns) / len(tier_churns), 4) if tier_churns else None
    max_tc = round(max(tier_churns), 4) if tier_churns else None
    mean_sc = round(math.fsum(scale_churns) / len(scale_churns), 4) if scale_churns else None

    return MonthlyTierReplay(
        version=TIER_VERSION,
        downgrade_buffer=params.downgrade_buffer,
        steps=tuple(steps),
        mean_tier_churn_rate=mean_tc,
        max_tier_churn_rate=max_tc,
        mean_scale_churn_rate=mean_sc,
    )
