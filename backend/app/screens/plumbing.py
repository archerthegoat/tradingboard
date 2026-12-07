"""Shared Pydantic contract and DB loader for descriptive macro plumbing (Page 1, Page 3, CLI)."""

from __future__ import annotations

import sqlite3
from typing import Literal

from pydantic import BaseModel, Field

from app.data import store
from app.domain import plumbing
from app.domain.calendar import AvailRule

PLUMBING_FRED_KEYS: tuple[str, ...] = (
    "SOFR",
    "IORB",
    "IOER",
    "RPONTSYD",
    "RRPONTSYD",
    "WRESBAL",
    "WALCL",
    "WDTGAL",
    "BAA10Y",
    "ANFCI",
    "NFCILEVERAGE",
)


class PlumbingPointModel(BaseModel):
    date: str
    value: float


class PlumbingSummaryModel(BaseModel):
    as_of: str | None
    funding_state: plumbing.FundingState
    sofr_iorb_bp: float | None
    sofr_iorb_5d_median_bp: float | None
    is_period_end_window: bool | None
    srf_takeup_bn: float | None
    rrp_buffer_bn: float | None
    reserves_tn: float | None
    baa10y_pct: float | None
    anfci: float | None
    nfci_leverage: float | None
    evidence_status: Literal["descriptive_only"] = plumbing.EVIDENCE_STATUS
    predictive_validity: Literal["NO-GO"] = plumbing.PREDICTIVE_VALIDITY
    methodology_version: str = plumbing.PLUMBING_VERSION
    admin_rate_source: plumbing.AdminRateSource | None = None
    period_end_ref_date: str | None = None
    period_end_reason: str | None = None
    obs_dates: dict[str, str | None] = Field(default_factory=dict)
    reasons: list[str] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    stale_inputs: list[str] = Field(default_factory=list)


class PlumbingSeriesModel(BaseModel):
    key: str
    label: str
    unit: str
    cadence: plumbing.PlumbingCadence
    source_ids: list[str]
    avail_rule: AvailRule
    events_eligible: bool
    obs_date: str | None
    available_date: str | None
    value: float | None
    change_1w: float | None
    change_1m: float | None
    expanding_percentile: float | None
    n_obs: int
    history_start_observed: str | None
    percentile_status: plumbing.PercentileStatus
    freshness_status: plumbing.FreshnessStatus
    expected_obs: str | None
    caveats: list[str]
    history: list[PlumbingPointModel]


class BalanceSheetComponentModel(BaseModel):
    key: str
    label: str
    basis: Literal["wednesday_level", "week_average"]
    unit: Literal["tn_usd"]
    obs_date: str | None
    value: float | None
    history: list[PlumbingPointModel]


class LeverageLegendModel(BaseModel):
    series: Literal["NFCILEVERAGE"]
    sign_state: plumbing.LeverageSignState
    positive_meaning: str
    negative_meaning: str
    zero_meaning: str
    methodology_caveat: str


class PlumbingPanelModel(BaseModel):
    as_of: str | None
    methodology_version: str
    evidence_status: Literal["descriptive_only"]
    predictive_validity: Literal["NO-GO"]
    summary: PlumbingSummaryModel
    reserves_4w_change_tn: float | None
    reserves_13w_change_tn: float | None
    srf_takeup_days_252: int | None
    sofr_iorb_5d_median_history: list[PlumbingPointModel]
    series: list[PlumbingSeriesModel]
    balance_sheet_obs_date: str | None
    balance_sheet_note: str
    balance_sheet_components: list[BalanceSheetComponentModel]
    leverage_legend: LeverageLegendModel
    caveats: list[str]


def _summary_model(s: plumbing.PlumbingSummary) -> PlumbingSummaryModel:
    return PlumbingSummaryModel(
        as_of=s.as_of,
        funding_state=s.funding_state,
        sofr_iorb_bp=s.sofr_iorb_bp,
        sofr_iorb_5d_median_bp=s.sofr_iorb_5d_median_bp,
        is_period_end_window=s.is_period_end_window,
        srf_takeup_bn=s.srf_takeup_bn,
        rrp_buffer_bn=s.rrp_buffer_bn,
        reserves_tn=s.reserves_tn,
        baa10y_pct=s.baa10y_pct,
        anfci=s.anfci,
        nfci_leverage=s.nfci_leverage,
        evidence_status=s.evidence_status,
        predictive_validity=s.predictive_validity,
        methodology_version=s.methodology_version,
        admin_rate_source=s.admin_rate_source,
        period_end_ref_date=s.period_end_ref_date,
        period_end_reason=s.period_end_reason,
        obs_dates=dict(s.obs_dates),
        reasons=list(s.reasons),
        missing_inputs=list(s.missing_inputs),
        stale_inputs=list(s.stale_inputs),
    )


def load_plumbing_panel(conn: sqlite3.Connection, as_of: str | None) -> PlumbingPanelModel:
    """Load raw FRED plumbing series from SQLite and build deterministic Page 3 panel."""
    raw = {key: store.get_series(conn, key) for key in PLUMBING_FRED_KEYS}
    panel = plumbing.build_plumbing_panel(raw, as_of=as_of)
    return PlumbingPanelModel(
        as_of=panel.as_of,
        methodology_version=panel.methodology_version,
        evidence_status=panel.evidence_status,
        predictive_validity=panel.predictive_validity,
        summary=_summary_model(panel.summary),
        reserves_4w_change_tn=panel.reserves_4w_change_tn,
        reserves_13w_change_tn=panel.reserves_13w_change_tn,
        srf_takeup_days_252=panel.srf_takeup_days_252,
        sofr_iorb_5d_median_history=[
            PlumbingPointModel(date=d, value=v) for d, v in panel.sofr_iorb_5d_median_history
        ],
        series=[
            PlumbingSeriesModel(
                key=sv.key,
                label=sv.label,
                unit=sv.unit,
                cadence=sv.cadence,
                source_ids=list(sv.source_ids),
                avail_rule=sv.avail_rule,
                events_eligible=sv.events_eligible,
                obs_date=sv.obs_date,
                available_date=sv.available_date,
                value=sv.value,
                change_1w=sv.change_1w,
                change_1m=sv.change_1m,
                expanding_percentile=sv.expanding_percentile,
                n_obs=sv.n_obs,
                history_start_observed=sv.history_start_observed,
                percentile_status=sv.percentile_status,
                freshness_status=sv.freshness_status,
                expected_obs=sv.expected_obs,
                caveats=list(sv.caveats),
                history=[PlumbingPointModel(date=d, value=v) for d, v in sv.history],
            )
            for sv in panel.series
        ],
        balance_sheet_obs_date=panel.balance_sheet_obs_date,
        balance_sheet_note=panel.balance_sheet_note,
        balance_sheet_components=[
            BalanceSheetComponentModel(
                key=comp.key,
                label=comp.label,
                basis=comp.basis,
                unit=comp.unit,
                obs_date=comp.obs_date,
                value=comp.value,
                history=[PlumbingPointModel(date=d, value=v) for d, v in comp.history],
            )
            for comp in panel.balance_sheet_components
        ],
        leverage_legend=LeverageLegendModel(
            series=panel.leverage_legend.series,
            sign_state=panel.leverage_legend.sign_state,
            positive_meaning=panel.leverage_legend.positive_meaning,
            negative_meaning=panel.leverage_legend.negative_meaning,
            zero_meaning=panel.leverage_legend.zero_meaning,
            methodology_caveat=panel.leverage_legend.methodology_caveat,
        ),
        caveats=list(panel.caveats),
    )


def load_plumbing_summary(conn: sqlite3.Connection, as_of: str | None) -> PlumbingSummaryModel:
    """Shared deterministic summary for Page 1 (`/api/screens/market`) and `tb snapshot market`."""
    return load_plumbing_panel(conn, as_of).summary
