"""Deterministic Risk & Inflection Event screen (`GET /api/screens/risk-signals`).

Strictly read-only and generation-cached (`tb.risk_signals/1`, zero watchlist reads,
zero personal positions, zero `adjclose`). Reuses `macro_stress` 4-pillar daily state machine
and canonical causal market loaders.
"""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.data import store
from app.deps import ReadConn
from app.domain import breadth, macro_stress, market, risk_events
from app.domain.calendar import available_on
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
        events=[
            RiskEventModel(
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
            for ev in result.events
        ],
        spx_series=SpxSeriesModel(
            dates=list(result.spx_series.dates),
            closes=list(result.spx_series.closes),
            sma200=list(result.spx_series.sma200),
        ),
        warnings=list(result.warnings),
    )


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


def _build_risk_signals_screen(
    conn: sqlite3.Connection,
    *,
    as_of: str | None = None,
) -> RiskSignalsScreen:
    cutoff = breadth_screen_mod.validate_as_of(as_of)
    raw_loader = _CausalLoader(conn, as_of=cutoff)
    spx_pts = raw_loader.bars("SPX")
    eff_as_of = cutoff if cutoff is not None else (spx_pts[-1][0][:10] if spx_pts else None)
    loader = raw_loader if cutoff is not None else _CausalLoader(conn, as_of=eff_as_of)

    breadth_map = _load_extended_breadth_50ma(conn, loader, as_of=eff_as_of)
    breadth_pts = sorted(breadth_map.items())
    # Keep macro_stress breadth window aligned with `/api/screens/market` (trailing 252 sessions)
    # so systemic regime state never diverges between `/market` and `/risk-signals`.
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

    vix_pts = market_screen._vix_freshest(loader)
    vix3m_pts = market_screen._vix3m(loader)
    rsp_pts = loader.bars("RSP")
    spy_pts = loader.bars("SPY")
    hy_avail = [
        (available_on(d, "t1"), v)
        for d, v in market.filter_causal(loader.fred("HY_OAS"), "t1", eff_as_of)
    ]
    baa_avail = [
        (available_on(d, "t1"), v)
        for d, v in market.filter_causal(loader.fred("BAA10Y"), "t1", eff_as_of)
    ]

    result = risk_events.evaluate_risk_events(
        spx=spx_pts,
        vix=vix_pts,
        vix3m=vix3m_pts,
        rsp=rsp_pts,
        spy=spy_pts,
        breadth_above_50ma_pct=breadth_pts,
        hy_oas=hy_avail,
        baa10y=baa_avail,
        macro_stress_series=stress_series,
        as_of=eff_as_of,
    )
    return _to_screen(result)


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
