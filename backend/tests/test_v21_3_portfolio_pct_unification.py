"""Unit tests for v21.3 unified 5Y valuation percentile alignment."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from app.screens import radar as radar_screen
from app.screens import valuation as valuation_screen


def _fake_row(
    *,
    rule: str | None,
    pb_pct: float | None = None,
    pe_pct: float | None = None,
    ps_pct: float | None = None,
    bands_pct: float | None = None,
    vl_status: str | None = None,
    vl_key: str | None = None,
    vl_pct: float | None = None,
):
    vl = (
        SimpleNamespace(
            status=vl_status,
            primary_multiple_key=vl_key,
            primary_multiple_pct_5y=vl_pct,
        )
        if vl_status is not None
        else None
    )
    return SimpleNamespace(
        primary_multiple_rule=rule,
        pb_5y=SimpleNamespace(percentile_5y=pb_pct),
        pe_5y=SimpleNamespace(percentile_5y=pe_pct),
        ps_5y=SimpleNamespace(percentile_5y=ps_pct),
        price_bands=SimpleNamespace(primary_percentile_5y=bands_pct),
        val_lite=vl,
    )


def test_resolve_row_pct_5y_aligns_mu_pe_with_val_lite() -> None:
    row = _fake_row(
        rule="PE",
        bands_pct=54.2,
        pe_pct=7.1,
        vl_status="ok",
        vl_key="pe",
        vl_pct=7.1,
    )
    assert radar_screen._resolve_row_pct_5y(row) == 7.1  # type: ignore[arg-type]


def test_resolve_row_pct_5y_suppresses_mismatched_bands_for_ev_sales_na() -> None:
    row = _fake_row(
        rule="EV/Sales",
        bands_pct=95.4,
        ps_pct=95.4,
        vl_status="ok",
        vl_key="ev_sales",
        vl_pct=None,
    )
    assert radar_screen._resolve_row_pct_5y(row) is None  # type: ignore[arg-type]


def test_resolve_row_pct_5y_preserves_pb_percentile_for_pb_rule() -> None:
    row = _fake_row(
        rule="PB",
        pb_pct=35.0,
        bands_pct=62.0,
        vl_status="ok",
        vl_key="pe",
        vl_pct=12.0,
    )
    assert radar_screen._resolve_row_pct_5y(row) == 35.0  # type: ignore[arg-type]


def test_resolve_row_pct_5y_does_not_leak_unaligned_val_lite_metric() -> None:
    # e.g. forward_pe_fy1 > 0 with eps_ttm <= 0 -> rule="PE", val_lite="ev_sales"
    mismatched_row = _fake_row(
        rule="PE",
        pe_pct=21.5,
        bands_pct=60.0,
        vl_status="ok",
        vl_key="ev_sales",
        vl_pct=88.0,
    )
    assert radar_screen._resolve_row_pct_5y(mismatched_row) == 21.5  # type: ignore[arg-type]

    # When rule is None, val_lite percentile is allowed cleanly.
    ruleless_row = _fake_row(
        rule=None,
        bands_pct=50.0,
        vl_status="ok",
        vl_key="ev_sales",
        vl_pct=33.2,
    )
    assert radar_screen._resolve_row_pct_5y(ruleless_row) == 33.2  # type: ignore[arg-type]


def test_resolve_row_pct_5y_fallback_when_val_lite_missing() -> None:
    pe_row = _fake_row(rule="PE", pe_pct=19.5, bands_pct=55.0)
    assert radar_screen._resolve_row_pct_5y(pe_row) == 19.5  # type: ignore[arg-type]

    no_pe_row = _fake_row(rule="PE", pe_pct=None, bands_pct=41.0)
    assert radar_screen._resolve_row_pct_5y(no_pe_row) == 41.0  # type: ignore[arg-type]

    ev_row = _fake_row(rule="EV/Sales", ps_pct=None, bands_pct=None)
    assert radar_screen._resolve_row_pct_5y(ev_row) is None  # type: ignore[arg-type]


def test_quick_fact_alerts_suppress_mrna_ev_sales_p95_with_val_lite() -> None:
    facts = SimpleNamespace(
        price_bands=SimpleNamespace(primary_percentile_5y=95.4),
        pe_5y=SimpleNamespace(percentile_5y=None),
        pb_5y=SimpleNamespace(percentile_5y=None),
        ps_5y=SimpleNamespace(percentile_5y=95.4),
        days_to_earnings=None,
        next_earnings=None,
    )
    vl = SimpleNamespace(
        status="ok",
        primary_multiple_key="ev_sales",
        primary_multiple_pct_5y=None,
    )
    alerts = valuation_screen._build_quick_fact_system_alerts(
        sym="MRNA",
        as_of="2026-12-28",
        facts=facts,  # type: ignore[arg-type]
        primary_rule="EV/Sales",
        sym_triggers=[],
        sym_briefs=[],
        now=datetime(2026, 12, 28, 22, 0, tzinfo=UTC),
        val_lite=vl,  # type: ignore[arg-type]
    )
    assert all(a.kind != "valuation_extreme_high" for a in alerts)


def test_resolve_aligned_pct_5y_handles_non_finite_and_cache_version_bump(monkeypatch) -> None:
    assert (
        valuation_screen.resolve_aligned_pct_5y(
            primary_multiple_rule="PE",
            price_bands_pct_5y=54.2,
            pe_pct_5y=float("nan"),
            pb_pct_5y=None,
            ps_pct_5y=None,
            val_lite=SimpleNamespace(  # type: ignore[arg-type]
                status="ok",
                primary_multiple_key="pe",
                primary_multiple_pct_5y=float("inf"),
            ),
        )
        is None
    )
    monkeypatch.setattr(valuation_screen, "_quick_fact_watermark", lambda _conn, _sym: "wm1")
    key = valuation_screen._quick_fact_cache_key(None, "MRNA")  # type: ignore[arg-type]
    assert key == "valuation:quick-fact:v2:MRNA:wm=wm1"
