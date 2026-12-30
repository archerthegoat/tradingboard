"""Deterministic Risk & Inflection Event screen + Event Detail & Risk-Overlay Lab routes.

Strictly read-only (`ReadConn`, zero watchlist reads, zero personal positions, zero `adjclose`).
Shared generation-cached `_RiskMarketBundle` (`memo.remember_obj`) feeds:
- `GET /api/screens/risk-signals` (`tb.risk_signals/1`, `memo.cached_response`)
- `GET /api/screens/risk-signals/events/{event_id}` (`tb.risk_event_detail/1`, `memo`)
- `GET /api/screens/risk-signals/lab/event` (`tb.risk_event_detail/1`, direct Pydantic)
- `GET /api/screens/risk-signals/lab/overlay` (`tb.risk_overlay_lab/1`, direct Pydantic)
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, BeforeValidator, Field

from app.data import store
from app.deps import ReadConn
from app.domain import breadth, macro_stress, market, risk_events, risk_overlay
from app.domain import total_return as tr
from app.domain.bars import Bar
from app.screens import breadth as breadth_screen_mod
from app.screens import market as market_screen
from app.screens import memo

router = APIRouter()

BREADTH_RISK_HISTORY_DAYS = 1260


class RegimeForwardStatsModel(BaseModel):
    regime: risk_events.RiskRegimeCode
    label_zh: str
    sample_count: int
    sample_count_20d: int
    sample_count_60d: int
    win_rate_20d: float | None = None
    win_rate_60d: float | None = None
    median_ret_20d: float | None = None
    median_ret_60d: float | None = None
    worst_dd_20d: float | None = None
    worst_dd_60d: float | None = None


class RiskRegimeSummaryModel(BaseModel):
    regime: risk_events.RiskRegimeCode
    label_zh: str
    macro_stress_state: macro_stress.MacroStressState
    stressed_pillar_count: int
    available_pillar_count: int
    hysteresis_active: bool
    calm_streak: int
    exit_required_days: int
    summary_zh: str
    spx_close: float | None = None
    spx_vs_200dma_pct: float | None = None
    spx_above_200dma: bool | None = None
    rsp_spy_20d_pct: float | None = None
    rsp_spy_63d_pct_rank: float | None = None
    vix_level: float | None = None
    vix_vix3m_ratio: float | None = None
    vix_term_state: Literal["contango", "flat", "backwardation", "unknown"]
    breadth_above_50ma_pct: float | None = None
    sample_start: str | None = None
    sample_end: str | None = None
    forward_stats: list[RegimeForwardStatsModel] = Field(default_factory=list)


class RiskEventModel(BaseModel):
    id: str
    name_zh: str
    category: risk_events.EventCategory
    status: risk_events.EventStatus
    rule_zh: str
    live_reading_zh: str
    distance_zh: str
    missing_reason: str | None = None
    source_used: str | None = None
    n_triggers: int
    sample_start: str | None = None
    sample_end: str | None = None
    sample_obs: int
    short_sample: bool
    cooldown_days: int
    last_triggered_date: str | None = None
    win_rate_10d: float | None = None
    win_rate_20d: float | None = None
    win_rate_60d: float | None = None
    median_ret_10d: float | None = None
    median_ret_20d: float | None = None
    median_ret_60d: float | None = None
    worst_dd_20d: float | None = None
    worst_dd_60d: float | None = None
    trigger_dates: list[str] = Field(default_factory=list)


class SpxSeriesModel(BaseModel):
    dates: list[str] = Field(default_factory=list)
    closes: list[float] = Field(default_factory=list)
    sma200: list[float | None] = Field(default_factory=list)


class RiskSignalsScreen(BaseModel):
    version: str = risk_events.RISK_SIGNALS_VERSION
    as_of: str | None = None
    cooldown_days: int = risk_events.COOLDOWN_TRADING_DAYS
    sample_start: str | None = None
    sample_end: str | None = None
    summary: RiskRegimeSummaryModel
    events: list[RiskEventModel] = Field(default_factory=list)
    spx_series: SpxSeriesModel
    warnings: list[str] = Field(default_factory=list)


class EventTriggerEpisodeModel(BaseModel):
    date: str
    spx_close: float
    indicator_value: float | None = None
    indicator_label_zh: str
    ret_5d: float | None = None
    ret_10d: float | None = None
    ret_20d: float | None = None
    ret_60d: float | None = None
    max_dd_20d: float | None = None
    max_dd_60d: float | None = None
    is_complete_60d: bool


class EventStudyPathPointModel(BaseModel):
    day: int
    median_pct: float
    p25_pct: float
    p75_pct: float
    worst_pct: float


class ActiveEpisodePointModel(BaseModel):
    day: int
    ret_pct: float


class ActiveEpisodePathModel(BaseModel):
    trigger_date: str
    points: list[ActiveEpisodePointModel] = Field(default_factory=list)


class IndicatorSubSeriesModel(BaseModel):
    name_zh: str
    unit: str
    threshold: float | None = None
    dates: list[str] = Field(default_factory=list)
    values: list[float | None] = Field(default_factory=list)


class RiskEventDetailScreen(BaseModel):
    version: str = risk_events.RISK_EVENT_DETAIL_VERSION
    as_of: str | None = None
    range: risk_events.EventRangeKey
    event: RiskEventModel
    n_10d: int
    n_20d: int
    n_60d: int
    n_complete_60d: int
    episodes: list[EventTriggerEpisodeModel] = Field(default_factory=list)
    event_study_path: list[EventStudyPathPointModel] = Field(default_factory=list)
    active_episode_path: ActiveEpisodePathModel | None = None
    spx_series: SpxSeriesModel
    indicator_series: IndicatorSubSeriesModel
    default_params: dict[str, Any] = Field(default_factory=dict)
    applied_params: dict[str, Any] = Field(default_factory=dict)
    exploratory_only: bool = False
    low_sample_warning: str | None = None
    warnings: list[str] = Field(default_factory=list)


class OverlayMetricsModel(BaseModel):
    cagr_pct: float | None = None
    max_dd_pct: float | None = None
    calmar: float | None = None
    excess_sharpe: float | None = None
    avg_exposure_pct: float | None = None
    switches: int = 0
    annualized_turnover: float | None = None
    friction_drag_bps_yr: float | None = None
    win_years_vs_bh_pct: float | None = None


class OverlayEraRowModel(BaseModel):
    key: Literal["early", "mid", "recent_5y"]
    label_zh: str
    start_date: str | None = None
    end_date: str | None = None
    n_days: int = 0
    overlay_cagr_pct: float | None = None
    benchmark_cagr_pct: float | None = None
    overlay_max_dd_pct: float | None = None
    benchmark_max_dd_pct: float | None = None
    overlay_excess_sharpe: float | None = None
    benchmark_excess_sharpe: float | None = None


class OverlaySeriesModel(BaseModel):
    dates: list[str] = Field(default_factory=list)
    overlay_nav: list[float] = Field(default_factory=list)
    benchmark_nav: list[float] = Field(default_factory=list)
    overlay_dd_pct: list[float] = Field(default_factory=list)
    benchmark_dd_pct: list[float] = Field(default_factory=list)
    exposure_pct: list[float] = Field(default_factory=list)


class RiskOverlayLabScreen(BaseModel):
    version: str = risk_overlay.RISK_OVERLAY_VERSION
    as_of: str | None = None
    target: risk_overlay.OverlayTarget
    rule: risk_overlay.OverlayRuleKey
    rule_label_zh: str
    rule_desc_zh: str
    defensive_exposure: risk_overlay.OverlayDefensiveExposure
    exit_confirm_days: int
    slippage_bps: float
    range: risk_overlay.OverlayRangeKey
    effective_start_date: str | None = None
    end_date: str | None = None
    n_sessions: int = 0
    return_basis: tr.ReturnBasis
    cash_yield: tr.CashYieldMode
    fill_convention_used: tr.FillConvention
    degraded_to_price_only: bool = False
    overlay_metrics: OverlayMetricsModel
    benchmark_metrics: OverlayMetricsModel
    series: OverlaySeriesModel
    era_breakdown: list[OverlayEraRowModel] = Field(default_factory=list)
    era_coverage_notes: list[str] = Field(default_factory=list)
    exploratory_only: bool = True
    exploratory_notice_zh: str
    low_sample_warning: str | None = None
    warnings: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _RiskMarketBundle:
    as_of: str | None
    spx: tuple[tuple[str, float], ...]
    spy: tuple[tuple[str, float], ...]
    qqq: tuple[tuple[str, float], ...]
    rsp: tuple[tuple[str, float], ...]
    vix: tuple[tuple[str, float], ...]
    vix3m: tuple[tuple[str, float], ...]
    hy_oas: tuple[tuple[str, float], ...]
    baa10y: tuple[tuple[str, float], ...]
    us3m: tuple[tuple[str, float], ...]
    breadth_above_50ma_pct: tuple[tuple[str, float], ...]
    bars_by_target: dict[str, tuple[Bar, ...]]
    dividends_by_target: dict[str, dict[str, float]]
    dividend_coverage_by_target: dict[str, tr.DividendCoverageWindow | None]
    macro_stress_series: tuple[macro_stress.DailyMacroStress, ...]
    macro_stress_no_live_mod: tuple[macro_stress.DailyMacroStress, ...]


def _load_extended_breadth_50ma(
    conn: sqlite3.Connection,
    loader: market_screen.Loader,
    *,
    as_of: str | None,
) -> dict[str, float]:
    """Compute up to ~5Y causal SP500 `% > 50MA` history strictly `<= as_of`."""
    members = market_screen._spx_members()
    if not members:
        return {}
    else:
        pass
    spy_vis = market.filter_causal(loader.bars("SPY"), "t0", as_of)
    session_dates = [d[:10] for d, _ in spy_vis[-BREADTH_RISK_HISTORY_DAYS:]]
    if not session_dates:
        return {}
    else:
        pass
    bar_limit = len(session_dates) + breadth.MA50_WINDOW + 10
    bars_map = store.recent_bars(conn, members, limit=bar_limit, as_of=as_of)
    hist = breadth.compute_breadth_history(
        members, bars_map, session_dates, limit=len(session_dates)
    )
    return {
        pt.date[:10]: float(pt.above_ma50_pct)
        for pt in hist
        if pt.gate_passed and pt.above_ma50_pct is not None
    }


class _CausalLoader(market_screen.Loader):
    """Point-in-time truncated `market.Loader` (`date <= as_of`) so series selectors never peek."""

    def __init__(self, conn: sqlite3.Connection, *, as_of: str | None) -> None:
        super().__init__(conn)
        self._as_of = as_of[:10] if as_of is not None else None

    def _clip(self, pts: list[tuple[str, float]]) -> list[tuple[str, float]]:
        if self._as_of is None:
            return pts
        else:
            cutoff = self._as_of
            return [(d, v) for d, v in pts if d[:10] <= cutoff]

    def preload_bars(self, symbols: list[str]) -> None:
        missing = [s for s in dict.fromkeys(symbols) if s not in self.cache]
        if missing:
            raw_map = store.batch_closes(self.conn, missing)
            for sym, pts in raw_map.items():
                self.cache[sym] = self._clip(pts)
        else:
            pass

    def bars(self, symbol: str) -> list[tuple[str, float]]:
        if symbol not in self.cache:
            self.cache[symbol] = self._clip(store.get_closes(self.conn, symbol))
        else:
            pass
        return self.cache[symbol]

    def fred(self, key: str) -> list[tuple[str, float]]:
        if ("fred", key) not in self.cache:
            self.cache[("fred", key)] = self._clip(store.get_series(self.conn, key))
        else:
            pass
        return self.cache[("fred", key)]


def _load_us3m_merged(
    conn: sqlite3.Connection,
    *,
    as_of: str | None,
) -> tuple[tuple[str, float], ...]:
    """Merge `series_points('US3M')` + `daily_bars('US3M')` strictly `<= as_of`."""
    us3m_by_date: dict[str, float] = {}
    for d, v in store.get_series(conn, "US3M"):
        dk = d[:10]
        if as_of is not None and dk > as_of:
            continue
        else:
            pass
        fv = float(v)
        if math.isfinite(fv):
            us3m_by_date[dk] = fv
        else:
            pass
    for b in store.get_bars(conn, "US3M"):
        dk = b.date[:10]
        if as_of is not None and dk > as_of:
            continue
        else:
            pass
        cv = float(b.close)
        if math.isfinite(cv):
            us3m_by_date[dk] = cv
        else:
            pass
    return tuple(sorted(us3m_by_date.items()))


def _load_risk_market_bundle(
    conn: sqlite3.Connection,
    as_of: str | None = None,
) -> _RiskMarketBundle:
    """Load & cache the full causal risk-signals + overlay bundle ONCE per DB generation."""
    cutoff = breadth_screen_mod.validate_as_of(as_of)
    bundle_key = f"risk_signals:bundle:v1:{cutoff or 'live'}"

    def _build() -> _RiskMarketBundle:
        raw_loader = _CausalLoader(conn, as_of=cutoff)
        spx_pts = raw_loader.bars("SPX")
        eff_as_of = cutoff if cutoff is not None else (spx_pts[-1][0][:10] if spx_pts else None)
        loader = raw_loader if cutoff is not None else _CausalLoader(conn, as_of=eff_as_of)

        breadth_map = _load_extended_breadth_50ma(conn, loader, as_of=eff_as_of)
        breadth_pts = tuple(sorted(breadth_map.items()))
        # Keep macro_stress breadth window aligned with `/api/screens/market` (trailing 252).
        stress_breadth_map = dict(breadth_pts[-market_screen.YEAR :])

        stress_inputs = market_screen.load_macro_stress_inputs(
            conn,
            as_of=eff_as_of,
            loader=loader,
            breadth_ma50_by_date=stress_breadth_map,
        )
        stress_series = macro_stress.evaluate_macro_stress_series(
            spx=stress_inputs.spx,
            breadth_above_50ma_pct=stress_inputs.breadth_above_50ma_pct,
            vix=stress_inputs.vix,
            vix3m=stress_inputs.vix3m,
            hy_oas=stress_inputs.hy_oas,
            baa10y=stress_inputs.baa10y,
            sofr_iorb_5d_bp=stress_inputs.sofr_iorb_5d_bp,
            real10y=stress_inputs.real10y,
            us10y=stress_inputs.us10y,
            us2y=stress_inputs.us2y,
            as_of=stress_inputs.as_of,
        )
        # Core macro_stress without live-only modifiers (`breadth_50ma`, `sofr_iorb`) for Overlay.
        stress_no_live = macro_stress.evaluate_macro_stress_series(
            spx=stress_inputs.spx,
            breadth_above_50ma_pct=None,
            vix=stress_inputs.vix,
            vix3m=stress_inputs.vix3m,
            hy_oas=None,
            baa10y=stress_inputs.baa10y,
            sofr_iorb_5d_bp=None,
            real10y=stress_inputs.real10y,
            us10y=stress_inputs.us10y,
            us2y=stress_inputs.us2y,
            as_of=stress_inputs.as_of,
        )

        target_cutoff = eff_as_of if eff_as_of is not None else cutoff
        bars_by_target: dict[str, tuple[Bar, ...]] = {}
        divs_by_target: dict[str, dict[str, float]] = {}
        cov_by_target: dict[str, tr.DividendCoverageWindow | None] = {}
        for sym in ("SPY", "QQQ"):
            raw_b = store.get_bars(conn, sym)
            if target_cutoff is not None:
                filtered_b = tuple(b for b in raw_b if b.date[:10] <= target_cutoff)
            else:
                filtered_b = tuple(raw_b)
            bars_by_target[sym] = filtered_b

            raw_d = store.get_dividends(conn, sym, end_date=target_cutoff)
            divs_by_target[sym] = {
                d[:10]: float(amt)
                for d, amt in raw_d
                if target_cutoff is None or d[:10] <= target_cutoff
            }
            raw_cov = store.get_dividend_coverage(conn, sym)
            if raw_cov is None:
                cov_by_target[sym] = None
            else:
                c_from, c_to, _ = raw_cov
                eff_to = min(c_to, target_cutoff) if target_cutoff is not None else c_to
                if c_from > eff_to:
                    cov_by_target[sym] = None
                else:
                    cov_by_target[sym] = tr.DividendCoverageWindow(
                        synced_from=c_from, synced_to=eff_to
                    )

        return _RiskMarketBundle(
            as_of=eff_as_of,
            spx=tuple(spx_pts),
            spy=tuple(loader.bars("SPY")),
            qqq=tuple(loader.bars("QQQ")),
            rsp=tuple(loader.bars("RSP")),
            vix=stress_inputs.vix,
            vix3m=stress_inputs.vix3m,
            hy_oas=stress_inputs.hy_oas,
            baa10y=stress_inputs.baa10y,
            us3m=_load_us3m_merged(conn, as_of=target_cutoff),
            breadth_above_50ma_pct=breadth_pts,
            bars_by_target=bars_by_target,
            dividends_by_target=divs_by_target,
            dividend_coverage_by_target=cov_by_target,
            macro_stress_series=stress_series,
            macro_stress_no_live_mod=stress_no_live,
        )

    return memo.remember_obj(conn, bundle_key, _build)


def _event_to_model(ev: risk_events.RiskEventReport) -> RiskEventModel:
    return RiskEventModel(
        id=ev.id,
        name_zh=ev.name_zh,
        category=ev.category,
        status=ev.status,
        rule_zh=ev.rule_zh,
        live_reading_zh=ev.live_reading_zh,
        distance_zh=ev.distance_zh,
        missing_reason=ev.missing_reason,
        source_used=ev.source_used,
        n_triggers=ev.n_triggers,
        sample_start=ev.sample_start,
        sample_end=ev.sample_end,
        sample_obs=ev.sample_obs,
        short_sample=ev.short_sample,
        cooldown_days=ev.cooldown_days,
        last_triggered_date=ev.last_triggered_date,
        win_rate_10d=ev.win_rate_10d,
        win_rate_20d=ev.win_rate_20d,
        win_rate_60d=ev.win_rate_60d,
        median_ret_10d=ev.median_ret_10d,
        median_ret_20d=ev.median_ret_20d,
        median_ret_60d=ev.median_ret_60d,
        worst_dd_20d=ev.worst_dd_20d,
        worst_dd_60d=ev.worst_dd_60d,
        trigger_dates=list(ev.trigger_dates),
    )


def _to_screen(result: risk_events.RiskSignalsResult) -> RiskSignalsScreen:
    s = result.summary
    return RiskSignalsScreen(
        version=result.version,
        as_of=result.as_of,
        cooldown_days=result.cooldown_days,
        sample_start=result.sample_start,
        sample_end=result.sample_end,
        summary=RiskRegimeSummaryModel(
            regime=s.regime,
            label_zh=s.label_zh,
            macro_stress_state=s.macro_stress_state,
            stressed_pillar_count=s.stressed_pillar_count,
            available_pillar_count=s.available_pillar_count,
            hysteresis_active=s.hysteresis_active,
            calm_streak=s.calm_streak,
            exit_required_days=s.exit_required_days,
            summary_zh=s.summary_zh,
            spx_close=s.spx_close,
            spx_vs_200dma_pct=s.spx_vs_200dma_pct,
            spx_above_200dma=s.spx_above_200dma,
            rsp_spy_20d_pct=s.rsp_spy_20d_pct,
            rsp_spy_63d_pct_rank=s.rsp_spy_63d_pct_rank,
            vix_level=s.vix_level,
            vix_vix3m_ratio=s.vix_vix3m_ratio,
            vix_term_state=s.vix_term_state,
            breadth_above_50ma_pct=s.breadth_above_50ma_pct,
            sample_start=s.sample_start,
            sample_end=s.sample_end,
            forward_stats=[
                RegimeForwardStatsModel(
                    regime=fs.regime,
                    label_zh=fs.label_zh,
                    sample_count=fs.sample_count,
                    sample_count_20d=fs.sample_count_20d,
                    sample_count_60d=fs.sample_count_60d,
                    win_rate_20d=fs.win_rate_20d,
                    win_rate_60d=fs.win_rate_60d,
                    median_ret_20d=fs.median_ret_20d,
                    median_ret_60d=fs.median_ret_60d,
                    worst_dd_20d=fs.worst_dd_20d,
                    worst_dd_60d=fs.worst_dd_60d,
                )
                for fs in s.forward_stats
            ],
        ),
        events=[_event_to_model(ev) for ev in result.events],
        spx_series=SpxSeriesModel(
            dates=list(result.spx_series.dates),
            closes=list(result.spx_series.closes),
            sma200=list(result.spx_series.sma200),
        ),
        warnings=list(result.warnings),
    )


def _to_event_detail_screen(res: risk_events.EventDetailResult) -> RiskEventDetailScreen:
    active_model = (
        ActiveEpisodePathModel(
            trigger_date=res.active_episode_path.trigger_date,
            points=[
                ActiveEpisodePointModel(day=pt.day, ret_pct=pt.ret_pct)
                for pt in res.active_episode_path.points
            ],
        )
        if res.active_episode_path is not None
        else None
    )
    return RiskEventDetailScreen(
        version=res.version,
        as_of=res.as_of,
        range=res.range_key,
        event=_event_to_model(res.event),
        n_10d=res.n_10d,
        n_20d=res.n_20d,
        n_60d=res.n_60d,
        n_complete_60d=res.n_complete_60d,
        episodes=[
            EventTriggerEpisodeModel(
                date=ep.date,
                spx_close=ep.spx_close,
                indicator_value=ep.indicator_value,
                indicator_label_zh=ep.indicator_label_zh,
                ret_5d=ep.ret_5d,
                ret_10d=ep.ret_10d,
                ret_20d=ep.ret_20d,
                ret_60d=ep.ret_60d,
                max_dd_20d=ep.max_dd_20d,
                max_dd_60d=ep.max_dd_60d,
                is_complete_60d=ep.is_complete_60d,
            )
            for ep in res.episodes
        ],
        event_study_path=[
            EventStudyPathPointModel(
                day=pt.day,
                median_pct=pt.median_pct,
                p25_pct=pt.p25_pct,
                p75_pct=pt.p75_pct,
                worst_pct=pt.worst_pct,
            )
            for pt in res.event_study_path
        ],
        active_episode_path=active_model,
        spx_series=SpxSeriesModel(
            dates=list(res.spx_series.dates),
            closes=list(res.spx_series.closes),
            sma200=list(res.spx_series.sma200),
        ),
        indicator_series=IndicatorSubSeriesModel(
            name_zh=res.indicator_series.name_zh,
            unit=res.indicator_series.unit,
            threshold=res.indicator_series.threshold,
            dates=list(res.indicator_series.dates),
            values=list(res.indicator_series.values),
        ),
        default_params=dict(res.default_params),
        applied_params=dict(res.applied_params),
        exploratory_only=res.exploratory_only,
        low_sample_warning=res.low_sample_warning,
        warnings=list(res.warnings),
    )


def _metrics_to_model(m: risk_overlay.OverlayMetrics) -> OverlayMetricsModel:
    return OverlayMetricsModel(
        cagr_pct=m.cagr_pct,
        max_dd_pct=m.max_dd_pct,
        calmar=m.calmar,
        excess_sharpe=m.excess_sharpe,
        avg_exposure_pct=m.avg_exposure_pct,
        switches=m.switches,
        annualized_turnover=m.annualized_turnover,
        friction_drag_bps_yr=m.friction_drag_bps_yr,
        win_years_vs_bh_pct=m.win_years_vs_bh_pct,
    )


def _to_overlay_lab_screen(res: risk_overlay.RiskOverlayResult) -> RiskOverlayLabScreen:
    return RiskOverlayLabScreen(
        version=res.version,
        as_of=res.as_of,
        target=res.target,
        rule=res.rule,
        rule_label_zh=res.rule_label_zh,
        rule_desc_zh=res.rule_desc_zh,
        defensive_exposure=res.defensive_exposure,
        exit_confirm_days=res.exit_confirm_days,
        slippage_bps=res.slippage_bps,
        range=res.range_key,
        effective_start_date=res.effective_start_date,
        end_date=res.end_date,
        n_sessions=res.n_sessions,
        return_basis=res.return_basis,
        cash_yield=res.cash_yield,
        fill_convention_used=res.fill_convention_used,
        degraded_to_price_only=res.degraded_to_price_only,
        overlay_metrics=_metrics_to_model(res.overlay_metrics),
        benchmark_metrics=_metrics_to_model(res.benchmark_metrics),
        series=OverlaySeriesModel(
            dates=list(res.series.dates),
            overlay_nav=list(res.series.overlay_nav),
            benchmark_nav=list(res.series.benchmark_nav),
            overlay_dd_pct=list(res.series.overlay_dd_pct),
            benchmark_dd_pct=list(res.series.benchmark_dd_pct),
            exposure_pct=list(res.series.exposure_pct),
        ),
        era_breakdown=[
            OverlayEraRowModel(
                key=r.key,
                label_zh=r.label_zh,
                start_date=r.start_date,
                end_date=r.end_date,
                n_days=r.n_days,
                overlay_cagr_pct=r.overlay_cagr_pct,
                benchmark_cagr_pct=r.benchmark_cagr_pct,
                overlay_max_dd_pct=r.overlay_max_dd_pct,
                benchmark_max_dd_pct=r.benchmark_max_dd_pct,
                overlay_excess_sharpe=r.overlay_excess_sharpe,
                benchmark_excess_sharpe=r.benchmark_excess_sharpe,
            )
            for r in res.era_breakdown
        ],
        era_coverage_notes=list(res.era_coverage_notes),
        exploratory_only=res.exploratory_only,
        exploratory_notice_zh=res.exploratory_notice_zh,
        low_sample_warning=res.low_sample_warning,
        warnings=list(res.warnings),
    )


def _build_risk_signals_screen(
    conn: sqlite3.Connection,
    *,
    as_of: str | None = None,
) -> RiskSignalsScreen:
    bundle = _load_risk_market_bundle(conn, as_of=as_of)
    result = risk_events.evaluate_risk_events(
        spx=bundle.spx,
        vix=bundle.vix,
        vix3m=bundle.vix3m,
        rsp=bundle.rsp,
        spy=bundle.spy,
        breadth_above_50ma_pct=bundle.breadth_above_50ma_pct,
        hy_oas=bundle.hy_oas,
        baa10y=bundle.baa10y,
        macro_stress_series=bundle.macro_stress_series,
        as_of=bundle.as_of,
    )
    return _to_screen(result)


def _build_event_detail_screen(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    range_key: risk_events.EventRangeKey = "MAX",
    as_of: str | None = None,
    overrides: risk_events.EventParamOverrides | None = None,
    exploratory_only: bool | None = None,
) -> RiskEventDetailScreen:
    bundle = _load_risk_market_bundle(conn, as_of=as_of)
    res = risk_events.evaluate_event_detail(
        event_id=event_id,
        spx=bundle.spx,
        vix=bundle.vix,
        vix3m=bundle.vix3m,
        rsp=bundle.rsp,
        spy=bundle.spy,
        breadth_above_50ma_pct=bundle.breadth_above_50ma_pct,
        hy_oas=bundle.hy_oas,
        baa10y=bundle.baa10y,
        as_of=bundle.as_of,
        overrides=overrides,
        range_key=range_key,
        exploratory_only=exploratory_only,
    )
    return _to_event_detail_screen(res)


def risk_signals_screen(
    conn: sqlite3.Connection,
    *,
    as_of: str | None = None,
) -> RiskSignalsScreen:
    validated = breadth_screen_mod.validate_as_of(as_of)
    key = "risk_signals:v1" if validated is None else f"risk_signals:v1:{validated}"
    return memo.remember(conn, key, lambda: _build_risk_signals_screen(conn, as_of=validated))


@router.get(
    "/api/screens/risk-signals",
    operation_id="getRiskSignalsScreen",
    response_model=RiskSignalsScreen,
)
def get_risk_signals_screen(
    request: Request,
    conn: ReadConn,
    as_of: str | None = None,
) -> Response:
    try:
        validated = breadth_screen_mod.validate_as_of(as_of)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    key = "risk_signals:v1" if validated is None else f"risk_signals:v1:{validated}"
    return memo.cached_response(
        request, conn, key, lambda: _build_risk_signals_screen(conn, as_of=validated)
    )


@router.get(
    "/api/screens/risk-signals/events/{event_id}",
    operation_id="getRiskSignalEventDetail",
    response_model=RiskEventDetailScreen,
)
def get_risk_signal_event_detail(
    request: Request,
    conn: ReadConn,
    event_id: str,
    chart_range: Annotated[risk_events.EventRangeKey, Query(alias="range")] = "MAX",
    as_of: str | None = None,
) -> Response:
    if event_id not in risk_events.DEFAULT_EVENT_PARAMS:
        raise HTTPException(404, f"Unknown risk event: {event_id}")
    else:
        pass
    try:
        validated = breadth_screen_mod.validate_as_of(as_of)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    key = f"risk_signals:event:v1:{event_id}:{chart_range}:{validated or 'live'}"
    return memo.cached_response(
        request,
        conn,
        key,
        lambda: _build_event_detail_screen(
            conn,
            event_id=event_id,
            range_key=chart_range,
            as_of=validated,
            exploratory_only=False,
        ),
    )


@router.get(
    "/api/screens/risk-signals/lab/event",
    operation_id="getRiskSignalEventLab",
    response_model=RiskEventDetailScreen,
)
def get_risk_signal_event_lab(
    conn: ReadConn,
    event_id: str,
    chart_range: Annotated[risk_events.EventRangeKey, Query(alias="range")] = "MAX",
    cooldown_days: Annotated[int, Query(ge=5, le=60)] = 20,
    spx_5d_drop_pct: Annotated[float | None, Query(ge=-12.0, le=-3.0)] = None,
    vix_min: Annotated[float | None, Query(ge=18.0, le=45.0)] = None,
    breadth_max_pct: Annotated[float | None, Query(ge=10.0, le=35.0)] = None,
    ratio_max: Annotated[float | None, Query(ge=0.88, le=1.00)] = None,
    confirm_days: Annotated[int | None, Query(ge=1, le=5)] = None,
    chg_20d_bp: Annotated[float | None, Query(ge=20.0, le=120.0)] = None,
    pct_1y_min: Annotated[float | None, Query(ge=70.0, le=95.0)] = None,
    credit_source: Annotated[risk_events.CreditSourceOption | None, Query()] = None,
    below_days: Annotated[int | None, Query(ge=1, le=10)] = None,
    dist_52w_pct: Annotated[float | None, Query(ge=-5.0, le=0.0)] = None,
    rsp_spy_20d_pct: Annotated[float | None, Query(ge=-6.0, le=-1.0)] = None,
    rsp_pct63_max: Annotated[float | None, Query(ge=5.0, le=25.0)] = None,
    as_of: str | None = None,
) -> RiskEventDetailScreen:
    if event_id not in risk_events.DEFAULT_EVENT_PARAMS:
        raise HTTPException(404, f"Unknown risk event: {event_id}")
    else:
        pass
    try:
        validated = breadth_screen_mod.validate_as_of(as_of)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    overrides = risk_events.EventParamOverrides(
        cooldown_days=cooldown_days,
        spx_5d_drop_pct=spx_5d_drop_pct,
        vix_min=vix_min,
        breadth_max_pct=breadth_max_pct,
        ratio_max=ratio_max,
        confirm_days=confirm_days,
        chg_20d_bp=chg_20d_bp,
        pct_1y_min=pct_1y_min,
        credit_source=credit_source,
        below_days=below_days,
        dist_52w_pct=dist_52w_pct,
        rsp_spy_20d_pct=rsp_spy_20d_pct,
        rsp_pct63_max=rsp_pct63_max,
    )
    return _build_event_detail_screen(
        conn,
        event_id=event_id,
        range_key=chart_range,
        as_of=validated,
        overrides=overrides,
        exploratory_only=True,
    )


def _coerce_query_int(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped and (
            stripped.isdigit() or (stripped.startswith("-") and stripped[1:].isdigit())
        ):
            return int(stripped)
        else:
            return value
    else:
        return value


@router.get(
    "/api/screens/risk-signals/lab/overlay",
    operation_id="getRiskOverlayLab",
    response_model=RiskOverlayLabScreen,
)
def get_risk_overlay_lab(
    conn: ReadConn,
    target: Annotated[risk_overlay.OverlayTarget, Query()] = "SPY",
    rule: Annotated[risk_overlay.OverlayRuleKey, Query()] = "macro_red",
    defensive_exposure: Annotated[
        risk_overlay.OverlayDefensiveExposure,
        BeforeValidator(_coerce_query_int),
        Query(),
    ] = 0,
    exit_confirm_days: Annotated[int, Query(ge=1, le=20)] = 3,
    slippage_bps: Annotated[float, Query(ge=0.0, le=50.0)] = 5.0,
    chart_range: Annotated[risk_overlay.OverlayRangeKey, Query(alias="range")] = "10Y",
    as_of: str | None = None,
) -> RiskOverlayLabScreen:
    try:
        validated = breadth_screen_mod.validate_as_of(as_of)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    bundle = _load_risk_market_bundle(conn, as_of=validated)
    res = risk_overlay.evaluate_risk_overlay(
        target=target,
        target_bars=bundle.bars_by_target.get(target, ()),
        target_dividends=bundle.dividends_by_target.get(target, {}),
        target_dividend_coverage=bundle.dividend_coverage_by_target.get(target),
        us3m_fixings=bundle.us3m,
        spx=bundle.spx,
        vix=bundle.vix,
        vix3m=bundle.vix3m,
        baa10y=bundle.baa10y,
        macro_stress_no_live_mod=bundle.macro_stress_no_live_mod,
        rule=rule,
        defensive_exposure=defensive_exposure,
        exit_confirm_days=exit_confirm_days,
        slippage_bps=slippage_bps,
        range_key=chart_range,
        as_of=bundle.as_of,
    )
    return _to_overlay_lab_screen(res)
