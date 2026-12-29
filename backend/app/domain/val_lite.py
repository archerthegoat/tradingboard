"""Pure zero-I/O `val-lite` EDGAR + Macro Valuation Engine (`v1`).

Deterministic 7-metric cross-watchlist valuation computed strictly from free SEC EDGAR
point-in-time facts (`filed <= as_of`), split-adjusted `daily_bars`, and `REAL10Y` / `SPX_CAPE`.
Zero LLM, zero `adjclose`, zero brittle keyword business-model classifier, `BARE_IF_LIMIT = 0`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.domain import valuation as v
from app.domain.bars import Bar
from app.domain.share_basis import ShareBasisReport, effective_shares, is_filing_blocked_by_conflict

VAL_LITE_VERSION = "v1"
MAX_FILING_STALE_DAYS = 210
MIN_VAL_LITE_MARGIN_QUARTERS = 8
VAL_LITE_DISCOUNT_SPREAD_PCT = 5.0
VAL_LITE_DISCOUNT_BOUNDS: tuple[float, float] = (8.0, 12.0)

VERDICT_CHEAP_MAX_PCT = 25.0
VERDICT_RICH_MIN_PCT = 75.0
VERDICT_CHEAP_MIN_EXCESS_PCT = 0.5
VERDICT_RICH_MAX_EXCESS_PCT = -0.5

RED_FLAG_MARGIN_PEAK_PCT = 80.0
RED_FLAG_HIGH_LEVERAGE_ND_EBITDA = 3.0
RED_FLAG_LOW_RUNWAY_QUARTERS = 8.0
RED_FLAG_SBC_MAX_FCF_RATIO = 0.20

ValLiteStatus = Literal["ok", "na"]
ValLitePrimaryMultipleKey = Literal["pe", "ev_sales"]
ValLiteVerdict = Literal["cheap", "fair", "rich", "mixed", "na"]
ValLiteRedFlagCode = Literal["margin_peak", "high_leverage", "neg_momentum", "sbc_heavy"]

VERDICT_LABELS_ZH: dict[ValLiteVerdict, str] = {
    "cheap": "便宜",
    "fair": "合理",
    "rich": "偏贵",
    "mixed": "分歧",
    "na": "N/A",
}

RED_FLAG_LABELS_ZH: dict[ValLiteRedFlagCode, str] = {
    "margin_peak": "利润率高位",
    "high_leverage": "高杠杆/低跑道",
    "neg_momentum": "动量转负",
    "sbc_heavy": "SBC 稀释偏重",
}


@dataclass(frozen=True, slots=True)
class ValLiteRedFlag:
    code: ValLiteRedFlagCode
    label_zh: str
    detail: str


@dataclass(frozen=True, slots=True)
class ValLiteResult:
    version: str
    status: ValLiteStatus
    na_reason: str | None
    as_of: str | None
    latest_filing_date: str | None
    filing_age_days: int | None
    primary_multiple_key: ValLitePrimaryMultipleKey | None
    primary_multiple: float | None
    primary_multiple_pct_5y: float | None
    normalized_ep_pct: float | None
    margin_cycle_pct_5y: float | None
    op_margin_pct_5y: float | None
    owner_fcf_yield_pct: float | None
    macro_rel_excess_yield_pct: float | None
    real10y_pct: float | None
    spx_excess_cape_yield_pct: float | None
    priced_in_gap_pct: float | None
    implied_growth_pct: float | None
    rev_cagr_3y_pct: float | None
    discount_rate_pct: float | None
    rev_yoy_pct: float | None
    gm_delta_4q_pp: float | None
    net_debt_ebitda: float | None
    cash_runway_quarters: float | None
    forward_eps: float | None
    forward_pe: float | None
    verdict: ValLiteVerdict
    verdict_label_zh: str
    red_flags: tuple[ValLiteRedFlag, ...]


def _na_result(
    reason: str,
    *,
    as_of: str | None = None,
    latest_filing_date: str | None = None,
    filing_age_days: int | None = None,
) -> ValLiteResult:
    return ValLiteResult(
        version=VAL_LITE_VERSION,
        status="na",
        na_reason=reason,
        as_of=as_of,
        latest_filing_date=latest_filing_date,
        filing_age_days=filing_age_days,
        primary_multiple_key=None,
        primary_multiple=None,
        primary_multiple_pct_5y=None,
        normalized_ep_pct=None,
        margin_cycle_pct_5y=None,
        op_margin_pct_5y=None,
        owner_fcf_yield_pct=None,
        macro_rel_excess_yield_pct=None,
        real10y_pct=None,
        spx_excess_cape_yield_pct=None,
        priced_in_gap_pct=None,
        implied_growth_pct=None,
        rev_cagr_3y_pct=None,
        discount_rate_pct=None,
        rev_yoy_pct=None,
        gm_delta_4q_pp=None,
        net_debt_ebitda=None,
        cash_runway_quarters=None,
        forward_eps=None,
        forward_pe=None,
        verdict="na",
        verdict_label_zh=VERDICT_LABELS_ZH["na"],
        red_flags=(),
    )


def _finite_opt(val: object) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    else:
        f = float(val)
        return f if math.isfinite(f) else None


def _signed_percentile_rank(
    values: Sequence[float],
    current: float | None,
    *,
    min_points: int = MIN_VAL_LITE_MARGIN_QUARTERS,
) -> float | None:
    """Empirical 0..100 mid-rank percentile supporting negative margins cleanly."""
    if current is None or not math.isfinite(current):
        return None
    else:
        pass
    usable = [x for x in values if math.isfinite(x)]
    if len(usable) < min_points:
        return None
    else:
        below = sum(1 for x in usable if x < current)
        equal = sum(1 for x in usable if x == current)
        rank = (below + 0.5 * equal) / len(usable) * 100.0
        return round(max(0.0, min(100.0, rank)), 1)


def _clamp_discount_rate(us10y_pct: float | None) -> float | None:
    if us10y_pct is None or not math.isfinite(us10y_pct):
        return None
    else:
        raw = us10y_pct + VAL_LITE_DISCOUNT_SPREAD_PCT
        lo, hi = VAL_LITE_DISCOUNT_BOUNDS
        return round(min(max(raw, lo), hi), 2)


def _classify_verdict(
    primary_pct_5y: float | None,
    macro_excess_pct: float | None,
) -> ValLiteVerdict:
    if (
        primary_pct_5y is None
        or macro_excess_pct is None
        or not math.isfinite(primary_pct_5y)
        or not math.isfinite(macro_excess_pct)
    ):
        return "na"
    elif (
        primary_pct_5y <= VERDICT_CHEAP_MAX_PCT and macro_excess_pct >= VERDICT_CHEAP_MIN_EXCESS_PCT
    ):
        return "cheap"
    elif primary_pct_5y >= VERDICT_RICH_MIN_PCT and macro_excess_pct <= VERDICT_RICH_MAX_EXCESS_PCT:
        return "rich"
    elif (
        VERDICT_CHEAP_MAX_PCT <= primary_pct_5y <= VERDICT_RICH_MIN_PCT
        and VERDICT_RICH_MAX_EXCESS_PCT <= macro_excess_pct <= VERDICT_CHEAP_MIN_EXCESS_PCT
    ):
        return "fair"
    else:
        return "mixed"


def _compute_gm_delta_4q_pp(income: Sequence[Mapping[str, object]]) -> float | None:
    """YoY 4-quarter gross margin delta in percentage points (`Q_t - Q_{t-4}`)."""
    if len(income) < 5:
        return None
    else:
        pass
    cur = income[-1]
    prev = income[-5]
    cur_dt = v._parse_optional_iso_day(cur.get("date"))
    prev_dt = v._parse_optional_iso_day(prev.get("date"))
    if cur_dt is None or prev_dt is None:
        return None
    else:
        pass
    span = (cur_dt - prev_dt).days
    if span < 330 or span > 400:
        return None
    else:
        pass
    cur_rev = v._pos_float(cur.get("revenue"))
    cur_gp = _finite_opt(cur.get("grossProfit"))
    prev_rev = v._pos_float(prev.get("revenue"))
    prev_gp = _finite_opt(prev.get("grossProfit"))
    if cur_rev is None or cur_gp is None or prev_rev is None or prev_gp is None:
        return None
    else:
        gm_cur = cur_gp / cur_rev * 100.0
        gm_prev = prev_gp / prev_rev * 100.0
        return round(gm_cur - gm_prev, 2)


def _compute_red_flags(
    *,
    margin_cycle_pct_5y: float | None,
    op_margin_pct_5y: float | None,
    ttm_net_margin_pct: float | None = None,
    ttm_op_margin_pct: float | None = None,
    net_debt_ebitda: float | None,
    cash_runway_quarters: float | None,
    rev_yoy_pct: float | None,
    gm_delta_4q_pp: float | None,
    fcf_ttm: float | None,
    sbc_ttm: float | None,
) -> tuple[ValLiteRedFlag, ...]:
    flags: list[ValLiteRedFlag] = []

    peak_parts: list[str] = []
    if (
        margin_cycle_pct_5y is not None
        and margin_cycle_pct_5y >= RED_FLAG_MARGIN_PEAK_PCT
        and ttm_net_margin_pct is not None
        and ttm_net_margin_pct > 0.0
        and (ttm_op_margin_pct is None or ttm_op_margin_pct > 0.0)
    ):
        peak_parts.append(f"净利率 5Y 分位 P{margin_cycle_pct_5y:.0f}")
    else:
        pass
    if (
        op_margin_pct_5y is not None
        and op_margin_pct_5y >= RED_FLAG_MARGIN_PEAK_PCT
        and ttm_op_margin_pct is not None
        and ttm_op_margin_pct > 0.0
    ):
        peak_parts.append(f"营业利润率 5Y 分位 P{op_margin_pct_5y:.0f}")
    else:
        pass
    if peak_parts:
        flags.append(
            ValLiteRedFlag(
                code="margin_peak",
                label_zh=RED_FLAG_LABELS_ZH["margin_peak"],
                detail=" / ".join(peak_parts) + "（≥ P80）",
            )
        )
    else:
        pass

    lev_parts: list[str] = []
    if net_debt_ebitda is not None and net_debt_ebitda > RED_FLAG_HIGH_LEVERAGE_ND_EBITDA:
        lev_parts.append(f"净债/EBITDA {net_debt_ebitda:.1f}x > 3.0x")
    else:
        pass
    if cash_runway_quarters is not None and cash_runway_quarters < RED_FLAG_LOW_RUNWAY_QUARTERS:
        lev_parts.append(f"现金跑道 {cash_runway_quarters:.1f} 季 < 8 季")
    else:
        pass
    if lev_parts:
        flags.append(
            ValLiteRedFlag(
                code="high_leverage",
                label_zh=RED_FLAG_LABELS_ZH["high_leverage"],
                detail=" / ".join(lev_parts),
            )
        )
    else:
        pass

    if (
        rev_yoy_pct is not None
        and gm_delta_4q_pp is not None
        and rev_yoy_pct < 0.0
        and gm_delta_4q_pp < 0.0
    ):
        flags.append(
            ValLiteRedFlag(
                code="neg_momentum",
                label_zh=RED_FLAG_LABELS_ZH["neg_momentum"],
                detail=f"营收同比 {rev_yoy_pct:+.1f}% 且毛利率 4QΔ {gm_delta_4q_pp:+.2f}pp",
            )
        )
    else:
        pass

    if (
        fcf_ttm is not None
        and fcf_ttm > 0.0
        and sbc_ttm is not None
        and sbc_ttm > RED_FLAG_SBC_MAX_FCF_RATIO * fcf_ttm
    ):
        sbc_ratio_pct = sbc_ttm / fcf_ttm * 100.0
        flags.append(
            ValLiteRedFlag(
                code="sbc_heavy",
                label_zh=RED_FLAG_LABELS_ZH["sbc_heavy"],
                detail=f"SBC 占自由现金流 {sbc_ratio_pct:.1f}%（> 20%）",
            )
        )
    else:
        pass

    return tuple(flags)


def compute_val_lite(
    *,
    bars: Sequence[Bar],
    fundamentals: Mapping[str, Sequence[Mapping[str, object]]],
    as_of: str | None = None,
    instrument_type: str = "stock",
    is_ifrs_20f: bool = False,
    us10y_pct: float | None = None,
    real10y_pct: float | None = None,
    spx_excess_cape_yield_pct: float | None = None,
    share_basis: ShareBasisReport | None = None,
    forward_eps: float | None = None,
) -> ValLiteResult:
    """Compute pure zero-I/O `val-lite` v1 valuation strictly respecting `filed <= as_of`."""
    if as_of is not None:
        v._parse_iso_day(as_of, "as_of")
    else:
        pass

    usable_bars = v._checked_bars(bars, as_of)
    effective_as_of = usable_bars[-1].date if usable_bars else as_of
    price = usable_bars[-1].close if usable_bars else None

    if instrument_type.strip().lower() == "etf":
        return _na_result("ETF 不适用个股估值", as_of=effective_as_of)
    elif is_ifrs_20f:
        return _na_result("20-F / IFRS 外币 ADR 暂不支持", as_of=effective_as_of)
    else:
        pass

    profile_list = fundamentals.get("profile") or ()
    profile = dict(profile_list[0]) if profile_list else {}
    if bool(profile.get("isAdr")):
        return _na_result("20-F / IFRS 外币 ADR 暂不支持", as_of=effective_as_of)
    else:
        pass

    if not usable_bars or price is None:
        return _na_result("缺少日线行情数据", as_of=effective_as_of)
    else:
        pass

    cutoff = effective_as_of or "9999-12-31"
    income = v._sorted_rows_as_of(fundamentals.get("income_quarter") or (), cutoff)
    cashflow = v._sorted_rows_as_of(fundamentals.get("cashflow_quarter") or (), cutoff)
    balance = v._sorted_rows_as_of(fundamentals.get("balance_quarter") or (), cutoff)

    if income and isinstance(income[-1].get("reportedCurrency"), str):
        rep_ccy = str(income[-1]["reportedCurrency"]).upper()
        if rep_ccy != "USD":
            return _na_result(f"非美元财报（{rep_ccy}）暂不支持", as_of=effective_as_of)
        else:
            pass
    else:
        pass

    if not income:
        return _na_result("缺少 SEC EDGAR 财报事实", as_of=effective_as_of)
    else:
        pass

    latest_known_day = v._row_known_day(income[-1])
    filing_age_days: int | None = None
    if latest_known_day is not None and effective_as_of is not None:
        as_of_dt = date.fromisoformat(effective_as_of)
        filed_dt = date.fromisoformat(latest_known_day)
        filing_age_days = (as_of_dt - filed_dt).days
        if filing_age_days > MAX_FILING_STALE_DAYS:
            return _na_result(
                f"财报超 {MAX_FILING_STALE_DAYS} 天未更新（已滞后 {filing_age_days} 天）",
                as_of=effective_as_of,
                latest_filing_date=latest_known_day,
                filing_age_days=filing_age_days,
            )
        else:
            pass
    else:
        pass

    basis = (
        share_basis if share_basis is not None else ShareBasisReport("no_edgar_facts", (), None, ())
    )
    series_core = v._build_multiple_series_core(
        usable_bars,
        income,
        balance,
        share_basis=basis,
    )

    eps_ttm = v._sum_last_4(income, "epsDiluted")
    ni_ttm = v._sum_last_4(income, "netIncome")
    rev_ttm = v._sum_last_4(income, "revenue")
    op_ttm = v._sum_last_4(income, "operatingIncome")
    ebitda_ttm = v._sum_last_4(income, "ebitda")

    ocf_ttm = v._sum_last_4(cashflow, "operatingCashFlow", "netCashProvidedByOperatingActivities")
    capex_ttm = v._sum_last_4(cashflow, "capitalExpenditure")
    sbc_ttm = v._sum_last_4(cashflow, "stockBasedCompensation")
    fcf_ttm = v._sum_last_4(cashflow, "freeCashFlow")
    if fcf_ttm is None and ocf_ttm is not None and capex_ttm is not None:
        fcf_ttm = ocf_ttm - abs(capex_ttm)
    else:
        pass

    if (
        income
        and basis.status != "conflict"
        and not is_filing_blocked_by_conflict(
            str(income[-1].get("sharesFiled") or "") or None, basis
        )
    ):
        shares = effective_shares(income[-1])
    else:
        shares = None
    market_cap = price * shares if shares is not None else None
    net_debt = v._effective_net_debt(balance[-1]) if balance else None
    enterprise_value = (
        market_cap + net_debt if market_cap is not None and net_debt is not None else None
    )
    cash_st = (
        _finite_opt(balance[-1].get("cashAndShortTermInvestments"))
        if balance and balance[-1].get("cashAndShortTermInvestments") is not None
        else (_finite_opt(balance[-1].get("cashAndCashEquivalents")) if balance else None)
    )

    # 1. Universal single primary multiple: TTM diluted EPS > 0 -> PE, else EV/Sales.
    if eps_ttm is not None and eps_ttm > 0.0:
        primary_key: ValLitePrimaryMultipleKey = "pe"
        primary_multiple = series_core.pe.stats.current
        primary_pct_5y = series_core.pe.stats.percentile_5y
    else:
        primary_key = "ev_sales"
        primary_multiple = series_core.ev_sales.stats.current
        primary_pct_5y = series_core.ev_sales.stats.percentile_5y

    # 2. Normalized E/P (%) = 5Y avg net margin * TTM revenue / market_cap * 100.
    q_net_margins: list[float] = []
    q_op_margins: list[float] = []
    for q in income[-20:]:
        qr = v._pos_float(q.get("revenue"))
        if qr is None:
            continue
        else:
            pass
        qni = _finite_opt(q.get("netIncome"))
        if qni is not None:
            q_net_margins.append(qni / qr * 100.0)
        else:
            pass
        qop = _finite_opt(q.get("operatingIncome"))
        if qop is not None:
            q_op_margins.append(qop / qr * 100.0)
        else:
            pass

    ttm_net_margin_pct = (
        ni_ttm / rev_ttm * 100.0
        if ni_ttm is not None and rev_ttm is not None and rev_ttm > 0
        else None
    )
    ttm_op_margin_pct = (
        op_ttm / rev_ttm * 100.0
        if op_ttm is not None and rev_ttm is not None and rev_ttm > 0
        else None
    )
    margin_cycle_pct_5y = _signed_percentile_rank(q_net_margins, ttm_net_margin_pct)
    op_margin_pct_5y = _signed_percentile_rank(q_op_margins, ttm_op_margin_pct)

    normalized_ep_pct: float | None = None
    if (
        len(q_net_margins) >= MIN_VAL_LITE_MARGIN_QUARTERS
        and rev_ttm is not None
        and rev_ttm > 0.0
        and market_cap is not None
        and market_cap > 0.0
    ):
        avg_nm_pct = sum(q_net_margins) / len(q_net_margins)
        norm_earnings = rev_ttm * (avg_nm_pct / 100.0)
        normalized_ep_pct = round(norm_earnings / market_cap * 100.0, 2)
    else:
        pass

    # 3. Owner FCF yield (%) = (CFO - CapEx - SBC) / EV * 100.
    owner_fcf_yield_pct: float | None = None
    if (
        fcf_ttm is not None
        and sbc_ttm is not None
        and enterprise_value is not None
        and enterprise_value > 0.0
    ):
        owner_fcf_yield_pct = round((fcf_ttm - sbc_ttm) / enterprise_value * 100.0, 2)
    else:
        pass

    # 4. Macro-relative excess yield (%) = (normalized_ep - real10y) - spx_excess_cape_yield.
    clean_real10y = round(real10y_pct, 2) if _finite_opt(real10y_pct) is not None else None
    clean_spx_erp = (
        round(spx_excess_cape_yield_pct, 2)
        if _finite_opt(spx_excess_cape_yield_pct) is not None
        else None
    )
    macro_rel_excess_yield_pct: float | None = None
    if normalized_ep_pct is not None and clean_real10y is not None and clean_spx_erp is not None:
        macro_rel_excess_yield_pct = round((normalized_ep_pct - clean_real10y) - clean_spx_erp, 2)
    else:
        pass

    # 5. Priced-in gap (%) = reverse-DCF implied growth (r = us10y + 5% clamped) - 3Y rev CAGR.
    disc_rate = _clamp_discount_rate(us10y_pct)
    implied_growth_pct: float | None = None
    if (
        disc_rate is not None
        and fcf_ttm is not None
        and fcf_ttm > 0.0
        and shares is not None
        and shares > 0.0
        and net_debt is not None
    ):
        implied_growth_pct = v.reverse_dcf(
            price,
            fcf_ttm,
            disc_rate,
            net_debt,
            shares,
            years=5,
            terminal=v.TERMINAL_GROWTH,
        )
    else:
        pass
    # Align subtraction/rounding with `valuation.compute_reverse_dcf_range` (2dp CAGR).
    rev_cagr_3y_pct = v.compute_revenue_cagr_3y_pct(income)
    priced_in_gap_pct: float | None = None
    if implied_growth_pct is not None and rev_cagr_3y_pct is not None:
        clean_cagr = round(rev_cagr_3y_pct, 2)
        priced_in_gap_pct = round(implied_growth_pct - clean_cagr, 2)
    else:
        pass

    # 6. Fundamental momentum: TTM revenue YoY (%) and 4Q gross margin delta (pp).
    rev_yoy_pct: float | None = None
    if len(income) >= 8 and rev_ttm is not None:
        prior_rev_ttm = v._sum_last_4(income[:-4], "revenue")
        if prior_rev_ttm is not None and prior_rev_ttm > 0.0:
            rev_yoy_pct = round((rev_ttm / prior_rev_ttm - 1.0) * 100.0, 2)
        else:
            pass
    else:
        pass
    gm_delta_4q_pp = _compute_gm_delta_4q_pp(income)

    # 7. Leverage / Runway: net_debt / EBITDA (or cash_runway_quarters when EBITDA <= 0).
    net_debt_ebitda: float | None = None
    cash_runway_quarters: float | None = None
    if ebitda_ttm is not None and ebitda_ttm > 0.0:
        if net_debt is not None:
            net_debt_ebitda = round(net_debt / ebitda_ttm, 2)
        else:
            pass
    elif ebitda_ttm is not None and ebitda_ttm <= 0.0:
        if fcf_ttm is not None and fcf_ttm < 0.0 and cash_st is not None and cash_st > 0.0:
            quarterly_burn = abs(fcf_ttm) / 4.0
            cash_runway_quarters = round(cash_st / quarterly_burn, 1)
        else:
            pass
    else:
        pass

    # Optional forward slot (only populated when external snapshot provided).
    clean_fwd_eps = round(float(forward_eps), 3) if _finite_opt(forward_eps) is not None else None
    fwd_pe = (
        round(price / clean_fwd_eps, 2)
        if clean_fwd_eps is not None and clean_fwd_eps > 0.0
        else None
    )

    verdict = _classify_verdict(primary_pct_5y, macro_rel_excess_yield_pct)
    red_flags = _compute_red_flags(
        margin_cycle_pct_5y=margin_cycle_pct_5y,
        op_margin_pct_5y=op_margin_pct_5y,
        ttm_net_margin_pct=ttm_net_margin_pct,
        ttm_op_margin_pct=ttm_op_margin_pct,
        net_debt_ebitda=net_debt_ebitda,
        cash_runway_quarters=cash_runway_quarters,
        rev_yoy_pct=rev_yoy_pct,
        gm_delta_4q_pp=gm_delta_4q_pp,
        fcf_ttm=fcf_ttm,
        sbc_ttm=sbc_ttm,
    )

    return ValLiteResult(
        version=VAL_LITE_VERSION,
        status="ok",
        na_reason=None,
        as_of=effective_as_of,
        latest_filing_date=latest_known_day,
        filing_age_days=filing_age_days,
        primary_multiple_key=primary_key,
        primary_multiple=primary_multiple,
        primary_multiple_pct_5y=primary_pct_5y,
        normalized_ep_pct=normalized_ep_pct,
        margin_cycle_pct_5y=margin_cycle_pct_5y,
        op_margin_pct_5y=op_margin_pct_5y,
        owner_fcf_yield_pct=owner_fcf_yield_pct,
        macro_rel_excess_yield_pct=macro_rel_excess_yield_pct,
        real10y_pct=clean_real10y,
        spx_excess_cape_yield_pct=clean_spx_erp,
        priced_in_gap_pct=priced_in_gap_pct,
        implied_growth_pct=implied_growth_pct,
        rev_cagr_3y_pct=rev_cagr_3y_pct,
        discount_rate_pct=disc_rate,
        rev_yoy_pct=rev_yoy_pct,
        gm_delta_4q_pp=gm_delta_4q_pp,
        net_debt_ebitda=net_debt_ebitda,
        cash_runway_quarters=cash_runway_quarters,
        forward_eps=clean_fwd_eps,
        forward_pe=fwd_pe,
        verdict=verdict,
        verdict_label_zh=VERDICT_LABELS_ZH[verdict],
        red_flags=red_flags,
    )
