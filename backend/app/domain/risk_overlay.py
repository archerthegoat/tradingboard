"""Pure causal Risk-Overlay Strategy Lab Engine (`tb.risk_overlay_lab/1`).

Strictly pure Python (zero I/O, zero `adjclose`, zero global RNG, `BARE_IF_LIMIT = 0`):
- Closed rule enum `OverlayRuleKey` evaluating deterministic risk-off exposure overlays on
  `SPY` or `QQQ` against an identical-basis Buy & Hold benchmark.
- `macro_*` rules strictly use `macro_stress` evaluated with `breadth_above_50ma_pct=None` and
  `sofr_iorb_5d_bp=None` (matching `pillars_production.P1_LIVE_ONLY_MODIFIERS` — zero sliding-252D
  look-ahead / survivorship bias).
- Reuses `app.domain.total_return.simulate_portfolio_returns` for BOTH Overlay and Buy & Hold over
  the EXACT SAME `[effective_start_date, end_date]` with IDENTICAL `return_basis` and `cash_yield`:
  `("total_return", "US3M")` when dividend coverage + non-stale `US3M` cover the window;
  otherwise symmetrically degrades BOTH to `("price_return_only", "none")` with an explicit warning.
- Computes annualized excess Sharpe over daily `US3M` cash accrual (NEVER raw return/vol).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.domain import macro_stress as ms
from app.domain import risk_events as re_dom
from app.domain import total_return as tr
from app.domain.bars import Bar

RISK_OVERLAY_VERSION = "tb.risk_overlay_lab/1"
LOW_SAMPLE_MIN_SWITCHES = 4
EXPLORATORY_NOTICE_ZH = (
    "本实验室仅供历史规律探索与风控规则对比，不构成任何交易或仓位建议，亦不写入已晋升策略库。"
)

OverlayTarget = Literal["SPY", "QQQ"]
OverlayRuleKey = Literal[
    "macro_red",
    "macro_caution_or_red",
    "spx_below_200dma",
    "vix_backwardation",
    "macro_red_or_spx200",
    "spx200_and_vix_inv",
]
OverlayDefensiveExposure = Literal[0, 25, 50, 75]
OverlayRangeKey = Literal["5Y", "10Y", "MAX"]

OVERLAY_RULE_LABELS_ZH: dict[OverlayRuleKey, str] = {
    "macro_red": "宏观高压防御 (红灯)",
    "macro_caution_or_red": "宏观谨慎或高压 (黄/红灯)",
    "spx_below_200dma": "SPX 跌破 200 日均线",
    "vix_backwardation": "VIX 期限倒挂 (≥1.0)",
    "macro_red_or_spx200": "宏观红灯 或 SPX 破 200 日线",
    "spx200_and_vix_inv": "SPX 破 200 日线 且 VIX 倒挂",
}

OVERLAY_RULE_DESC_ZH: dict[OverlayRuleKey, str] = {
    "macro_red": "统一宏观四柱（不含短样本实时修正项）进入高压防御时切换防御仓位",
    "macro_caution_or_red": (
        "统一宏观四柱（不含短样本实时修正项）进入谨慎观察或高压防御时切换防御仓位"
    ),
    "spx_below_200dma": "SPX 收盘低于 200 日简单均线时切换防御仓位",
    "vix_backwardation": "前瞻波动期限结构倒挂（VIX/VIX3M ≥ 1.00）时切换防御仓位",
    "macro_red_or_spx200": "宏观高压防御或 SPX 跌破 200 日均线任一触发时切换防御仓位",
    "spx200_and_vix_inv": "SPX 跌破 200 日均线且 VIX/VIX3M 倒挂同时满足时切换防御仓位",
}

_RANGE_SESSIONS: dict[OverlayRangeKey, int | None] = {
    "5Y": 1260,
    "10Y": 2520,
    "MAX": None,
}


@dataclass(frozen=True, slots=True)
class OverlayMetrics:
    cagr_pct: float | None
    max_dd_pct: float | None
    calmar: float | None
    excess_sharpe: float | None
    avg_exposure_pct: float | None
    switches: int
    annualized_turnover: float | None
    friction_drag_bps_yr: float | None
    win_years_vs_bh_pct: float | None


@dataclass(frozen=True, slots=True)
class OverlayEraRow:
    key: Literal["early", "mid", "recent_5y"]
    label_zh: str
    start_date: str | None
    end_date: str | None
    n_days: int
    overlay_cagr_pct: float | None
    benchmark_cagr_pct: float | None
    overlay_max_dd_pct: float | None
    benchmark_max_dd_pct: float | None
    overlay_excess_sharpe: float | None
    benchmark_excess_sharpe: float | None


@dataclass(frozen=True, slots=True)
class OverlaySeries:
    dates: tuple[str, ...]
    overlay_nav: tuple[float, ...]
    benchmark_nav: tuple[float, ...]
    overlay_dd_pct: tuple[float, ...]
    benchmark_dd_pct: tuple[float, ...]
    exposure_pct: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class RiskOverlayResult:
    version: str
    as_of: str | None
    target: OverlayTarget
    rule: OverlayRuleKey
    rule_label_zh: str
    rule_desc_zh: str
    defensive_exposure: OverlayDefensiveExposure
    exit_confirm_days: int
    slippage_bps: float
    range_key: OverlayRangeKey
    effective_start_date: str | None
    end_date: str | None
    n_sessions: int
    return_basis: tr.ReturnBasis
    cash_yield: tr.CashYieldMode
    fill_convention_used: tr.FillConvention
    degraded_to_price_only: bool
    overlay_metrics: OverlayMetrics
    benchmark_metrics: OverlayMetrics
    series: OverlaySeries
    era_breakdown: tuple[OverlayEraRow, ...]
    era_coverage_notes: tuple[str, ...]
    exploratory_only: bool
    exploratory_notice_zh: str
    low_sample_warning: str | None
    warnings: tuple[str, ...]


def _span_years(start_iso: str, end_iso: str, fallback_days: int) -> float:
    delta = (date.fromisoformat(end_iso) - date.fromisoformat(start_iso)).days
    if delta > 0:
        return float(delta) / 365.25
    elif fallback_days > 0:
        return float(fallback_days) / 252.0
    else:
        return 0.0


def _compute_excess_sharpe(days: Sequence[tr.DailyLegAccounting]) -> float | None:
    """Annualized excess return over daily US3M cash accrual divided by annualized excess vol."""
    if len(days) < 2:
        return None
    else:
        pass
    excess = [rec.r_stage_b - rec.cash_accrual for rec in days]
    n = len(excess)
    mean_ex = math.fsum(excess) / float(n)
    var_ex = math.fsum((x - mean_ex) ** 2 for x in excess) / float(n - 1)
    std_ex = math.sqrt(max(0.0, var_ex))
    if std_ex < 1e-10:
        return 0.0 if abs(mean_ex) < 1e-10 else None
    else:
        return round((mean_ex / std_ex) * math.sqrt(252.0), 2)


def _compute_drawdown_series(equities: Sequence[float]) -> tuple[list[float], float | None]:
    if not equities:
        return [], None
    else:
        pass
    peak = equities[0]
    dds: list[float] = []
    worst = 0.0
    for eq in equities:
        if eq > peak:
            peak = eq
        else:
            pass
        dd = ((eq / peak) - 1.0) * 100.0 if peak > 0.0 else 0.0
        dds.append(round(dd, 2))
        if dd < worst:
            worst = dd
        else:
            pass
    return dds, round(worst, 2)


def _compute_subperiod_stats(
    dates: Sequence[str],
    days: Sequence[tr.DailyLegAccounting],
    start_idx: int,
    end_idx: int,
) -> tuple[float | None, float | None, float | None]:
    if end_idx <= start_idx or start_idx < 0 or end_idx >= len(days):
        return None, None, None
    else:
        pass
    legs = days[start_idx + 1 : end_idx + 1]
    if not legs:
        return None, None, None
    else:
        pass
    eq = 1.0
    peak = 1.0
    worst_dd = 0.0
    for rec in legs:
        eq *= 1.0 + rec.r_stage_b
        if eq > peak:
            peak = eq
        else:
            pass
        dd = (eq / peak - 1.0) * 100.0 if peak > 0.0 else 0.0
        if dd < worst_dd:
            worst_dd = dd
        else:
            pass
    years = _span_years(dates[start_idx], dates[end_idx], len(legs))
    cagr = round((eq ** (1.0 / years) - 1.0) * 100.0, 2) if years > 0.0 and eq > 0.0 else None
    sharpe = _compute_excess_sharpe(legs)
    return cagr, round(worst_dd, 2), sharpe


def _compute_win_years_pct(
    ov_legs: Sequence[tr.DailyLegAccounting],
    bh_legs: Sequence[tr.DailyLegAccounting],
) -> float | None:
    if not ov_legs or len(ov_legs) != len(bh_legs):
        return None
    else:
        pass
    by_year: dict[str, tuple[float, float, int]] = {}
    for ov_r, bh_r in zip(ov_legs, bh_legs, strict=True):
        yr = ov_r.date[:4]
        ov_acc, bh_acc, cnt = by_year.get(yr, (1.0, 1.0, 0))
        by_year[yr] = (ov_acc * (1.0 + ov_r.r_stage_b), bh_acc * (1.0 + bh_r.r_stage_b), cnt + 1)
    qual = [(ov_a, bh_a) for ov_a, bh_a, cnt in by_year.values() if cnt >= 20]
    if not qual:
        qual = [(ov_a, bh_a) for ov_a, bh_a, _ in by_year.values()]
    else:
        pass
    if not qual:
        return None
    else:
        wins = sum(1 for ov_a, bh_a in qual if ov_a > bh_a)
        return round(100.0 * float(wins) / float(len(qual)), 1)


def _compute_metrics(
    series: tr.PortfolioReturnSeries,
    *,
    avg_exposure_pct: float,
    switches: int,
    benchmark_legs: Sequence[tr.DailyLegAccounting] | None,
) -> tuple[OverlayMetrics, list[float]]:
    legs = series.days[1:]
    equities = [rec.equity_b for rec in series.days]
    dd_series, max_dd = _compute_drawdown_series(equities)
    years = _span_years(series.dates[0], series.dates[-1], len(legs))
    if years > 0.0 and series.final_equity_b > 0.0:
        cagr_b = (series.final_equity_b ** (1.0 / years) - 1.0) * 100.0
    else:
        cagr_b = None
    if years > 0.0 and series.final_equity_a > 0.0:
        cagr_a = (series.final_equity_a ** (1.0 / years) - 1.0) * 100.0
    else:
        cagr_a = None

    if cagr_b is None or max_dd is None or abs(max_dd) < 1e-9:
        calmar: float | None = None
    else:
        calmar = round(cagr_b / abs(max_dd), 2)

    ex_sharpe = _compute_excess_sharpe(legs)
    init_turnover = series.days[1].turnover if len(series.days) > 1 else 0.0
    ongoing_turnover = max(0.0, series.total_turnover - init_turnover)
    ann_turnover = round(ongoing_turnover / years, 2) if years > 0.0 else None
    if cagr_a is not None and cagr_b is not None:
        drag_bps = round(max(0.0, (cagr_a - cagr_b) * 100.0), 1)
    else:
        drag_bps = None
    win_yrs = _compute_win_years_pct(legs, benchmark_legs) if benchmark_legs is not None else None

    return (
        OverlayMetrics(
            cagr_pct=round(cagr_b, 2) if cagr_b is not None else None,
            max_dd_pct=max_dd,
            calmar=calmar,
            excess_sharpe=ex_sharpe,
            avg_exposure_pct=round(avg_exposure_pct, 1),
            switches=switches,
            annualized_turnover=ann_turnover,
            friction_drag_bps_yr=drag_bps,
            win_years_vs_bh_pct=win_yrs,
        ),
        dd_series,
    )


def _empty_overlay_metrics() -> OverlayMetrics:
    return OverlayMetrics(
        cagr_pct=None,
        max_dd_pct=None,
        calmar=None,
        excess_sharpe=None,
        avg_exposure_pct=None,
        switches=0,
        annualized_turnover=None,
        friction_drag_bps_yr=None,
        win_years_vs_bh_pct=None,
    )


def _empty_overlay_result(
    *,
    as_of: str | None,
    target: OverlayTarget,
    rule: OverlayRuleKey,
    defensive_exposure: OverlayDefensiveExposure,
    exit_confirm_days: int,
    slippage_bps: float,
    range_key: OverlayRangeKey,
    warning_msg: str,
) -> RiskOverlayResult:
    return RiskOverlayResult(
        version=RISK_OVERLAY_VERSION,
        as_of=as_of[:10] if as_of is not None else None,
        target=target,
        rule=rule,
        rule_label_zh=OVERLAY_RULE_LABELS_ZH[rule],
        rule_desc_zh=OVERLAY_RULE_DESC_ZH[rule],
        defensive_exposure=defensive_exposure,
        exit_confirm_days=exit_confirm_days,
        slippage_bps=slippage_bps,
        range_key=range_key,
        effective_start_date=None,
        end_date=None,
        n_sessions=0,
        return_basis="price_return_only",
        cash_yield="none",
        fill_convention_used="next_close",
        degraded_to_price_only=True,
        overlay_metrics=_empty_overlay_metrics(),
        benchmark_metrics=_empty_overlay_metrics(),
        series=OverlaySeries(
            dates=(),
            overlay_nav=(),
            benchmark_nav=(),
            overlay_dd_pct=(),
            benchmark_dd_pct=(),
            exposure_pct=(),
        ),
        era_breakdown=(),
        era_coverage_notes=(warning_msg,),
        exploratory_only=True,
        exploratory_notice_zh=EXPLORATORY_NOTICE_ZH,
        low_sample_warning=warning_msg,
        warnings=(warning_msg,),
    )


def _build_era_breakdown(
    dates: Sequence[str],
    ov_res: tr.PortfolioReturnSeries,
    bh_res: tr.PortfolioReturnSeries,
) -> tuple[tuple[OverlayEraRow, ...], list[str]]:
    n = len(dates)
    notes: list[str] = []
    specs: list[tuple[Literal["early", "mid", "recent_5y"], str, int | None, int | None]]
    if n <= 1260:
        specs = [
            ("early", "早期", None, None),
            ("mid", "中期", None, None),
            ("recent_5y", "近5年", 0, n - 1),
        ]
        notes.append("当前所选区间不超过 5 年，仅展示「近5年」子区间统计。")
    else:
        recent_start = n - 1260
        if recent_start >= 252:
            mid_start = recent_start // 2
            specs = [
                ("early", "早期", 0, mid_start),
                ("mid", "中期", mid_start, recent_start),
                ("recent_5y", "近5年", recent_start, n - 1),
            ]
        else:
            specs = [
                ("early", "早期", None, None),
                ("mid", "中期", 0, recent_start),
                ("recent_5y", "近5年", recent_start, n - 1),
            ]
            notes.append("近 5 年之前样本不足 1 年，未单独拆分「早期」子区间。")

    rows: list[OverlayEraRow] = []
    for key, label_zh, s_i, e_i in specs:
        if s_i is None or e_i is None or e_i <= s_i:
            rows.append(
                OverlayEraRow(
                    key=key,
                    label_zh=label_zh,
                    start_date=None,
                    end_date=None,
                    n_days=0,
                    overlay_cagr_pct=None,
                    benchmark_cagr_pct=None,
                    overlay_max_dd_pct=None,
                    benchmark_max_dd_pct=None,
                    overlay_excess_sharpe=None,
                    benchmark_excess_sharpe=None,
                )
            )
        else:
            ov_c, ov_dd, ov_sh = _compute_subperiod_stats(dates, ov_res.days, s_i, e_i)
            bh_c, bh_dd, bh_sh = _compute_subperiod_stats(dates, bh_res.days, s_i, e_i)
            rows.append(
                OverlayEraRow(
                    key=key,
                    label_zh=label_zh,
                    start_date=dates[s_i],
                    end_date=dates[e_i],
                    n_days=(e_i - s_i),
                    overlay_cagr_pct=ov_c,
                    benchmark_cagr_pct=bh_c,
                    overlay_max_dd_pct=ov_dd,
                    benchmark_max_dd_pct=bh_dd,
                    overlay_excess_sharpe=ov_sh,
                    benchmark_excess_sharpe=bh_sh,
                )
            )
    return tuple(rows), notes


def _clean_bars(bars: Sequence[Bar] | None, as_of: str | None) -> list[Bar]:
    if not bars:
        return []
    else:
        pass
    cutoff = as_of[:10] if as_of is not None else None
    by_day: dict[str, Bar] = {}
    for b in bars:
        d = b.date[:10]
        if cutoff is not None and d > cutoff:
            continue
        else:
            pass
        if not math.isfinite(b.close) or b.close <= 0.0:
            continue
        else:
            pass
        by_day[d] = b
    return [by_day[d] for d in sorted(by_day)]


def evaluate_risk_overlay(
    *,
    target: OverlayTarget,
    target_bars: Sequence[Bar] | None,
    target_dividends: Mapping[str, float] | None = None,
    target_dividend_coverage: tr.DividendCoverageWindow | None = None,
    us3m_fixings: Sequence[tuple[str, float]] | None = None,
    spx: Sequence[tuple[str, float]] | None = None,
    vix: Sequence[tuple[str, float]] | None = None,
    vix3m: Sequence[tuple[str, float]] | None = None,
    baa10y: Sequence[tuple[str, float]] | None = None,
    real10y: Sequence[tuple[str, float]] | None = None,
    us10y: Sequence[tuple[str, float]] | None = None,
    us2y: Sequence[tuple[str, float]] | None = None,
    macro_stress_no_live_mod: Sequence[ms.DailyMacroStress] | None = None,
    rule: OverlayRuleKey = "macro_red",
    defensive_exposure: OverlayDefensiveExposure = 0,
    exit_confirm_days: int = 3,
    slippage_bps: float = 5.0,
    range_key: OverlayRangeKey = "10Y",
    as_of: str | None = None,
) -> RiskOverlayResult:
    """Evaluate a pure causal risk-overlay rule vs identical-basis Buy & Hold (`<= as_of`)."""
    if target not in ("SPY", "QQQ"):
        raise ValueError(f"unsupported overlay target: {target!r}")
    else:
        pass
    if rule not in OVERLAY_RULE_LABELS_ZH:
        raise ValueError(f"unsupported overlay rule: {rule!r}")
    else:
        pass
    if defensive_exposure not in (0, 25, 50, 75):
        raise ValueError(f"unsupported defensive_exposure: {defensive_exposure!r}")
    else:
        pass
    if isinstance(exit_confirm_days, bool) or not (1 <= int(exit_confirm_days) <= 20):
        raise ValueError(f"invalid exit_confirm_days: {exit_confirm_days!r}")
    else:
        pass
    if (
        isinstance(slippage_bps, bool)
        or not math.isfinite(float(slippage_bps))
        or slippage_bps < 0.0
        or slippage_bps > 50.0
    ):
        raise ValueError(f"invalid slippage_bps: {slippage_bps!r}")
    else:
        pass
    if range_key not in _RANGE_SESSIONS:
        raise ValueError(f"invalid range_key: {range_key!r}")
    else:
        pass

    clean_bars = _clean_bars(target_bars, as_of)
    if len(clean_bars) < 2:
        return _empty_overlay_result(
            as_of=as_of,
            target=target,
            rule=rule,
            defensive_exposure=defensive_exposure,
            exit_confirm_days=int(exit_confirm_days),
            slippage_bps=float(slippage_bps),
            range_key=range_key,
            warning_msg=f"标的 {target} 有效交易日不足，无法运行策略对比。",
        )
    else:
        pass

    eff_as_of = as_of[:10] if as_of is not None else clean_bars[-1].date[:10]
    target_dates = [b.date[:10] for b in clean_bars]
    bars_map = {b.date[:10]: b for b in clean_bars}

    # Build rule signals strictly causally (`<= eff_as_of`).
    needs_macro = rule in ("macro_red", "macro_caution_or_red", "macro_red_or_spx200")
    needs_spx200 = rule in ("spx_below_200dma", "macro_red_or_spx200", "spx200_and_vix_inv")
    needs_vix_inv = rule in ("vix_backwardation", "spx200_and_vix_inv")

    ms_by_date: dict[str, ms.MacroStressState] = {}
    if needs_macro:
        if macro_stress_no_live_mod is not None:
            ms_series = macro_stress_no_live_mod
        else:
            ms_series = ms.evaluate_macro_stress_series(
                spx=spx,
                breadth_above_50ma_pct=None,
                vix=vix,
                vix3m=vix3m,
                hy_oas=None,
                baa10y=baa10y,
                sofr_iorb_5d_bp=None,
                real10y=real10y,
                us10y=us10y,
                us2y=us2y,
                as_of=eff_as_of,
            )
        for row in ms_series:
            d_k = row.date[:10]
            if d_k <= eff_as_of and row.state != "unknown":
                ms_by_date[d_k] = row.state
            else:
                pass
    else:
        pass

    spx_below_by_date: dict[str, bool] = {}
    if needs_spx200:
        spx_clean = ms._clean_series(spx, as_of=eff_as_of, positive_only=True)
        spx_closes = [v for _, v in spx_clean]
        sma200 = re_dom._compute_sma(spx_closes, 200)
        for idx, (d_s, px_s) in enumerate(spx_clean):
            sm = sma200[idx]
            if sm is not None:
                spx_below_by_date[d_s] = px_s < sm
            else:
                pass
    else:
        pass

    vix_inv_by_date: dict[str, bool] = {}
    if needs_vix_inv:
        vix_clean = ms._clean_series(vix, as_of=eff_as_of, positive_only=True)
        vix3m_clean = ms._clean_series(vix3m, as_of=eff_as_of, positive_only=True)
        vix_al = re_dom._align_as_of_series(target_dates, vix_clean)
        vix3m_al = re_dom._align_as_of_series(target_dates, vix3m_clean)
        for i, day in enumerate(target_dates):
            va = vix_al[i]
            v3 = vix3m_al[i]
            if va is not None and v3 is not None and v3[1] > 0.0:
                vix_inv_by_date[day] = (va[1] / v3[1]) >= 1.0
            else:
                pass
    else:
        pass

    # Evaluate raw defensive flag across `target_dates` with strict availability tracking.
    raw_signal_by_date: dict[str, bool | None] = {}
    first_rule_date: str | None = None
    for day in target_dates:
        flag: bool | None
        if rule == "macro_red":
            st = ms_by_date.get(day)
            flag = (st == "high") if st is not None else None
        elif rule == "macro_caution_or_red":
            st = ms_by_date.get(day)
            flag = (st in ("caution", "high")) if st is not None else None
        elif rule == "spx_below_200dma":
            flag = spx_below_by_date.get(day)
        elif rule == "vix_backwardation":
            flag = vix_inv_by_date.get(day)
        elif rule == "macro_red_or_spx200":
            st = ms_by_date.get(day)
            sb = spx_below_by_date.get(day)
            flag = ((st == "high") or sb) if (st is not None and sb is not None) else None
        else:
            sb = spx_below_by_date.get(day)
            vi = vix_inv_by_date.get(day)
            flag = (sb and vi) if (sb is not None and vi is not None) else None
        raw_signal_by_date[day] = flag
        if first_rule_date is None and flag is not None:
            first_rule_date = day
        else:
            pass

    if first_rule_date is None:
        return _empty_overlay_result(
            as_of=eff_as_of,
            target=target,
            rule=rule,
            defensive_exposure=defensive_exposure,
            exit_confirm_days=int(exit_confirm_days),
            slippage_bps=float(slippage_bps),
            range_key=range_key,
            warning_msg=f"规则「{OVERLAY_RULE_LABELS_ZH[rule]}」所需历史信号样本不足，暂无法回测。",
        )
    else:
        pass

    target_start = target_dates[0]
    limit = _RANGE_SESSIONS[range_key]
    range_start = (
        target_dates[0] if limit is None else target_dates[max(0, len(target_dates) - limit)]
    )
    effective_start = max(target_start, first_rule_date, range_start)
    eval_dates = [d for d in target_dates if d >= effective_start]
    if len(eval_dates) < 2:
        return _empty_overlay_result(
            as_of=eff_as_of,
            target=target,
            rule=rule,
            defensive_exposure=defensive_exposure,
            exit_confirm_days=int(exit_confirm_days),
            slippage_bps=float(slippage_bps),
            range_key=range_key,
            warning_msg="截断至共同有效起点后交易日不足 2 日，无法运行策略对比。",
        )
    else:
        pass

    # Run exit-confirm hysteresis causally from `first_rule_date` so range slicing has warm state.
    in_defensive = False
    calm_streak = 0
    eff_exit_days = int(exit_confirm_days)
    state_by_date: dict[str, bool] = {}
    for day in target_dates:
        if day < first_rule_date:
            continue
        else:
            pass
        sig = raw_signal_by_date.get(day)
        if sig is True:
            in_defensive = True
            calm_streak = 0
        elif sig is False:
            if in_defensive:
                calm_streak += 1
                if calm_streak >= eff_exit_days:
                    in_defensive = False
                    calm_streak = 0
                else:
                    pass
            else:
                calm_streak = 0
        else:
            # Missing single-day auxiliary observation holds prior state causally without jumping.
            pass
        state_by_date[day] = in_defensive

    def_weight = float(defensive_exposure) / 100.0
    ov_weights: list[dict[str, float]] = []
    bh_weights: list[dict[str, float]] = []
    exposure_pct_list: list[float] = []
    switches = 0
    prev_def: bool | None = None
    for day in eval_dates:
        cur_def = state_by_date.get(day, False)
        if prev_def is not None and cur_def != prev_def:
            switches += 1
        else:
            pass
        prev_def = cur_def
        w = def_weight if cur_def else 1.0
        ov_weights.append({target: w})
        bh_weights.append({target: 1.0})
        exposure_pct_list.append(round(w * 100.0, 1))

    warnings: list[str] = []
    eval_bars = [bars_map[d] for d in eval_dates]
    try:
        tr.validate_real_open_window(eval_bars, symbol=target)
        fill_conv: tr.FillConvention = "next_open"
    except ValueError:
        fill_conv = "next_close"
        warnings.append(
            f"{target} 在该区间存在缺失真实开盘价的交易日，"
            "成交口径已自动回退为次日收盘 (next_close)。"
        )

    divs_clean: dict[str, float] = {}
    if target_dividends:
        for ex_d, amt in target_dividends.items():
            dk = ex_d[:10]
            if dk <= eff_as_of and math.isfinite(float(amt)) and float(amt) >= 0.0:
                divs_clean[dk] = float(amt)
            else:
                pass
    else:
        pass
    cov_clamped: tr.DividendCoverageWindow | None = None
    if target_dividend_coverage is not None:
        eff_cov_to = min(target_dividend_coverage.synced_to[:10], eff_as_of)
        if target_dividend_coverage.synced_from[:10] <= eff_cov_to:
            cov_clamped = tr.DividendCoverageWindow(
                synced_from=target_dividend_coverage.synced_from[:10],
                synced_to=eff_cov_to,
            )
        else:
            pass
    else:
        pass
    us3m_clean = ms._clean_series(us3m_fixings, as_of=eff_as_of)

    costs = tr.CostAssumptions(slippage_bps=float(slippage_bps))
    bars_by_sym = {target: {d: bars_map[d] for d in eval_dates}}
    divs_by_sym = {target: divs_clean}
    cov_by_sym = {target: cov_clamped}

    # Attempt identical Total-Return + US3M basis for BOTH Overlay and Buy & Hold;
    # otherwise symmetrically degrade BOTH to price_return_only + none.
    degraded = False
    try:
        tr.prepare_accounting_context(
            eval_dates,
            bars_by_sym,
            divs_by_sym,
            fill_convention=fill_conv,
            cash_yield="US3M",
            costs=costs,
            us3m_fixings=us3m_clean,
            coverage_by_symbol=cov_by_sym,
            symbols=[target],
            required_return_basis="total_return",
        )
        eff_cash_yield: tr.CashYieldMode = "US3M"
        eff_return_basis: tr.ReturnBasis = "total_return"
    except ValueError:
        degraded = True
        eff_cash_yield = "none"
        eff_return_basis = "price_return_only"
        warnings.append(
            "所选区间缺少完整分红覆盖或连续 3 个月美债现金利率，已将策略与基准同步降级为"
            "纯价格收益（现金收益 0%），确保对比口径严格一致。"
        )

    ov_sim = tr.simulate_portfolio_returns(
        eval_dates,
        bars_by_sym,
        divs_by_sym,
        ov_weights,
        fill_convention=fill_conv,
        cash_yield=eff_cash_yield,
        costs=costs,
        us3m_fixings=us3m_clean if eff_cash_yield == "US3M" else None,
        coverage_by_symbol=cov_by_sym if eff_return_basis == "total_return" else {},
        symbols=[target],
        required_return_basis=eff_return_basis,
    )
    bh_sim = tr.simulate_portfolio_returns(
        eval_dates,
        bars_by_sym,
        divs_by_sym,
        bh_weights,
        fill_convention=fill_conv,
        cash_yield=eff_cash_yield,
        costs=costs,
        us3m_fixings=us3m_clean if eff_cash_yield == "US3M" else None,
        coverage_by_symbol=cov_by_sym if eff_return_basis == "total_return" else {},
        symbols=[target],
        required_return_basis=eff_return_basis,
    )

    avg_ov_exp = math.fsum(exposure_pct_list) / float(len(exposure_pct_list))
    ov_metrics, ov_dd = _compute_metrics(
        ov_sim,
        avg_exposure_pct=avg_ov_exp,
        switches=switches,
        benchmark_legs=bh_sim.days[1:],
    )
    bh_metrics, bh_dd = _compute_metrics(
        bh_sim,
        avg_exposure_pct=100.0,
        switches=0,
        benchmark_legs=None,
    )

    era_rows, era_notes = _build_era_breakdown(eval_dates, ov_sim, bh_sim)
    if effective_start > max(target_start, range_start):
        era_notes.insert(
            0,
            f"规则「{OVERLAY_RULE_LABELS_ZH[rule]}」所需信号自 {effective_start} 起可用，"
            "策略与基准起点已同步截断至该日。",
        )
    else:
        pass

    if switches < LOW_SAMPLE_MIN_SWITCHES:
        low_warn: str | None = (
            f"该规则在所选区间仅触发 {switches} 次防御切换（<{LOW_SAMPLE_MIN_SWITCHES} 次），"
            "样本切换偏少，历史表现仅供参考。"
        )
    else:
        low_warn = None

    return RiskOverlayResult(
        version=RISK_OVERLAY_VERSION,
        as_of=eff_as_of,
        target=target,
        rule=rule,
        rule_label_zh=OVERLAY_RULE_LABELS_ZH[rule],
        rule_desc_zh=OVERLAY_RULE_DESC_ZH[rule],
        defensive_exposure=defensive_exposure,
        exit_confirm_days=eff_exit_days,
        slippage_bps=float(slippage_bps),
        range_key=range_key,
        effective_start_date=eval_dates[0],
        end_date=eval_dates[-1],
        n_sessions=len(eval_dates),
        return_basis=ov_sim.return_basis,
        cash_yield=ov_sim.cash_yield,
        fill_convention_used=ov_sim.fill_convention,
        degraded_to_price_only=degraded,
        overlay_metrics=ov_metrics,
        benchmark_metrics=bh_metrics,
        series=OverlaySeries(
            dates=tuple(eval_dates),
            overlay_nav=tuple(round(rec.equity_b * 100.0, 2) for rec in ov_sim.days),
            benchmark_nav=tuple(round(rec.equity_b * 100.0, 2) for rec in bh_sim.days),
            overlay_dd_pct=tuple(ov_dd),
            benchmark_dd_pct=tuple(bh_dd),
            exposure_pct=tuple(exposure_pct_list),
        ),
        era_breakdown=era_rows,
        era_coverage_notes=tuple(era_notes),
        exploratory_only=True,
        exploratory_notice_zh=EXPLORATORY_NOTICE_ZH,
        low_sample_warning=low_warn,
        warnings=tuple(warnings),
    )


__all__ = [
    "EXPLORATORY_NOTICE_ZH",
    "LOW_SAMPLE_MIN_SWITCHES",
    "OVERLAY_RULE_DESC_ZH",
    "OVERLAY_RULE_LABELS_ZH",
    "RISK_OVERLAY_VERSION",
    "OverlayDefensiveExposure",
    "OverlayEraRow",
    "OverlayMetrics",
    "OverlayRangeKey",
    "OverlayRuleKey",
    "OverlaySeries",
    "OverlayTarget",
    "RiskOverlayResult",
    "evaluate_risk_overlay",
]
