"""Tests for v25 PR 1: Event Detail, Event Lab & Risk-Overlay Strategy Lab.

Covers (`BARE_IF_LIMIT = 0`, 100% synthetic fixtures, zero I/O in domain):
1. PIT truncation bit-identity for Event Detail, Event Lab & Overlay Lab (domain + SQLite HTTP).
2. Complete-60D Cohort non-jump invariant (`event_study_path` day 0..60 constant cohort,
   in-progress `<60D` trigger excluded into `active_episode_path`, incomplete horizons `None`).
3. `range=5Y/10Y/MAX` windowing (`MAX` has NO 2520 cap) and single-source parity with Radar.
4. `BAA10Y` default long-sample credit selection, zero raw `HY_OAS` in Chinese copy, Lab
   `credit_source="hy_oas"` override, and strict `short_sample` gate (`obs<756 | n<10 | n60<8`).
5. Risk-Overlay Lab Total-Return + `US3M` parity vs symmetric `price_return_only` fallback,
   `next_open` vs flat-bar `next_close` fallback, and `VIX3M` effective-start clamping + 3 eras.
6. Excess-over-US3M Sharpe invariant: an all-cash defensive strategy in a 5% US3M environment
   MUST have `excess_sharpe == 0.0` (never raw return/vol Sharpe > 20!).
7. Zero 252D-breadth / SOFR-IORB live-modifier leakage into Overlay Lab `macro_*` rules.
8. HTTP error & cache contracts: unknown `event_id` 404, out-of-range params 422, invalid `as_of`
   400, ETag/304 + `memo.is_pinned_key("risk_signals:...")`, and non-cached Lab routes.
"""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.data import store
from app.deps import get_now
from app.domain import risk_events as re_dom
from app.domain import risk_overlay as ro_dom
from app.domain import total_return as tr
from app.domain.bars import Bar
from app.main import app as main_app
from app.screens import memo


def _trading_days(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _make_bars_from_closes(
    series: list[tuple[str, float]], *, flat_ohlc: bool = False
) -> list[Bar]:
    bars: list[Bar] = []
    for d, c in series:
        if flat_ohlc:
            bars.append(Bar(date=d, open=c, high=c, low=c, close=c, volume=1_000_000.0))
        else:
            bars.append(
                Bar(
                    date=d,
                    open=round(c * 0.999, 4),
                    high=round(c * 1.006, 4),
                    low=round(c * 0.994, 4),
                    close=round(c, 4),
                    volume=1_000_000.0,
                )
            )
    return bars


def _make_long_synthetic_market(
    n: int = 2700,
) -> dict[str, list[tuple[str, float]]]:
    days = _trading_days(date(2015, 1, 2), n)
    spx: list[tuple[str, float]] = []
    spy: list[tuple[str, float]] = []
    qqq: list[tuple[str, float]] = []
    rsp: list[tuple[str, float]] = []
    vix: list[tuple[str, float]] = []
    vix3m: list[tuple[str, float]] = []
    baa10y: list[tuple[str, float]] = []
    hy_oas: list[tuple[str, float]] = []
    real10y: list[tuple[str, float]] = []
    us10y: list[tuple[str, float]] = []
    us2y: list[tuple[str, float]] = []
    us3m: list[tuple[str, float]] = []
    breadth: list[tuple[str, float]] = []

    px = 2000.0
    for i, d in enumerate(days):
        # Periodic controlled drawdowns + recoveries so detectors & overlay rules fire cleanly.
        cycle = i % 220
        if 150 <= cycle <= 156:
            px *= 0.982
            v_lvl = 31.0 + (cycle - 150) * 1.0
            v3_lvl = 28.0
            baa_lvl = 2.65
            hy_lvl = 5.40
            b_lvl = 16.0
        elif cycle == 157:
            px *= 1.012  # stabilization tick for panic_washout
            v_lvl = 30.0
            v3_lvl = 29.0
            baa_lvl = 2.70
            hy_lvl = 5.50
            b_lvl = 19.0
        elif 158 <= cycle <= 165:
            px *= 1.006
            v_lvl = 22.0
            v3_lvl = 25.0  # ratio 0.88 < 0.95 -> vix_inversion_exit
            baa_lvl = 2.10
            hy_lvl = 4.30
            b_lvl = 42.0
        else:
            px *= 1.0007
            v_lvl = 15.0 + (i % 5) * 0.2
            v3_lvl = 18.5 + (i % 4) * 0.1
            baa_lvl = 1.60 + ((i % 7) - 3) * 0.01
            hy_lvl = 3.20 + ((i % 7) - 3) * 0.02
            b_lvl = 64.0

        spx.append((d, px))
        spy.append((d, px * 0.1))
        qqq.append((d, px * 0.08 * (1.0 + 0.0001 * i)))
        rsp.append((d, px * 0.04))
        vix.append((d, v_lvl))
        vix3m.append((d, v3_lvl))
        baa10y.append((d, baa_lvl))
        # Short HY_OAS history (trailing 500 sessions only, like FRED 3Y cap vs 1990+ BAA10Y).
        if i >= n - 500:
            hy_oas.append((d, hy_lvl))
        else:
            pass
        real10y.append((d, 1.2 + 0.0002 * i))
        us10y.append((d, 3.5 + ((i % 11) - 5) * 0.02))
        us2y.append((d, 3.2 + ((i % 9) - 4) * 0.02))
        us3m.append((d, 4.5))
        breadth.append((d, b_lvl))

    return {
        "days": [(d, float(i)) for i, d in enumerate(days)],
        "spx": spx,
        "spy": spy,
        "qqq": qqq,
        "rsp": rsp,
        "vix": vix,
        "vix3m": vix3m,
        "baa10y": baa10y,
        "hy_oas": hy_oas,
        "real10y": real10y,
        "us10y": us10y,
        "us2y": us2y,
        "us3m": us3m,
        "breadth": breadth,
    }


def test_complete_60d_cohort_non_jump_and_active_episode_path() -> None:
    days = _trading_days(date(2020, 1, 2), 900)
    spx_v = [3000.0 + i * 1.5 for i in range(900)]
    vix_v = [15.0 for _ in range(900)]

    # Create 2 complete-60D triggers at idx 200 and 450, plus 1 incomplete (<60D) at idx 880!
    for trig in (200, 450, 880):
        for k in range(trig - 5, trig):
            spx_v[k] = spx_v[k - 1] * 0.980
            vix_v[k] = 32.0
        spx_v[trig] = spx_v[trig - 1] * 1.01
        vix_v[trig] = 30.0
        # Dramatic post-trigger move on the incomplete trigger (idx 880..899) to prove
        # it NEVER contaminates the Complete-60D event_study_path!
        if trig == 880:
            for k in range(trig + 1, 900):
                spx_v[k] = spx_v[k - 1] * 0.97
        else:
            for k in range(trig + 1, trig + 65):
                spx_v[k] = spx_v[k - 1] * 1.002

    spx = list(zip(days, spx_v, strict=True))
    vix = list(zip(days, vix_v, strict=True))
    detail = re_dom.evaluate_event_detail(
        event_id="panic_washout",
        spx=spx,
        vix=vix,
        range_key="MAX",
    )

    assert detail.event.n_triggers == 3
    assert detail.n_60d == 2
    assert detail.n_complete_60d == 2
    assert detail.n_10d == 3
    assert detail.n_20d == 2  # idx 880 only has 19 forward bars (899 - 880 = 19 < 20)

    # Newest-first sorting; incomplete episode has strictly None for unavailable future horizons.
    assert [ep.date for ep in detail.episodes] == [days[880], days[450], days[200]]
    newest = detail.episodes[0]
    assert newest.is_complete_60d is False
    assert newest.ret_5d is not None
    assert newest.ret_10d is not None
    assert newest.ret_20d is None
    assert newest.ret_60d is None
    assert newest.max_dd_20d is None
    assert newest.max_dd_60d is None
    assert detail.episodes[1].is_complete_60d is True
    assert detail.episodes[2].is_complete_60d is True

    # Complete-60D path: 61 points (day 0..60), all strictly positive from the 2 complete episodes
    # (zero jump from the crashing active episode at idx 880!).
    assert len(detail.event_study_path) == 61
    assert detail.event_study_path[0].day == 0
    assert detail.event_study_path[0].median_pct == 0.0
    assert detail.event_study_path[60].day == 60
    assert detail.event_study_path[60].median_pct == detail.event.median_ret_60d
    for pt in detail.event_study_path[1:]:
        assert pt.worst_pct > 0.0  # crashing active episode was NOT mixed into days 1..19!
        assert pt.p25_pct <= pt.median_pct <= pt.p75_pct

    # Active in-progress episode surfaced cleanly in `active_episode_path`.
    assert detail.active_episode_path is not None
    assert detail.active_episode_path.trigger_date == days[880]
    assert len(detail.active_episode_path.points) == 900 - 880
    assert detail.active_episode_path.points[0].day == 0
    assert detail.active_episode_path.points[0].ret_pct == 0.0
    assert detail.active_episode_path.points[-1].ret_pct < -30.0


def test_baa10y_default_human_copy_credit_override_and_short_sample_gate() -> None:
    mkt = _make_long_synthetic_market(n=2700)
    # BAA10Y has 2700 obs, HY_OAS has 500 obs -> default MUST pick BAA10Y!
    detail_def = re_dom.evaluate_event_detail(
        event_id="credit_stress_spike",
        spx=mkt["spx"],
        hy_oas=mkt["hy_oas"],
        baa10y=mkt["baa10y"],
        range_key="MAX",
    )
    assert detail_def.event.source_used == "BAA10Y"
    assert detail_def.applied_params["credit_source"] == "baa10y"
    assert "投资级信用利差 (BAA10Y)" in detail_def.event.live_reading_zh
    assert "高收益利差" in detail_def.event.live_reading_zh
    assert "HY_OAS" not in detail_def.event.live_reading_zh
    assert "HY_OAS" not in detail_def.event.rule_zh
    assert "HY_OAS" not in detail_def.event.distance_zh
    # MAX range returns all 2700 points (NO 2520 cap!), 10Y=2520, 5Y=1260.
    assert len(detail_def.spx_series.dates) == 2700
    assert len(detail_def.indicator_series.dates) == 2700

    detail_10y = re_dom.evaluate_event_detail(
        event_id="credit_stress_spike",
        spx=mkt["spx"],
        hy_oas=mkt["hy_oas"],
        baa10y=mkt["baa10y"],
        range_key="10Y",
    )
    assert len(detail_10y.spx_series.dates) == 2520
    detail_5y = re_dom.evaluate_event_detail(
        event_id="credit_stress_spike",
        spx=mkt["spx"],
        hy_oas=mkt["hy_oas"],
        baa10y=mkt["baa10y"],
        range_key="5Y",
    )
    assert len(detail_5y.spx_series.dates) == 1260

    # Strict short_sample gate: >= 756 obs AND >= 10 triggers AND >= 8 complete 60D -> False!
    assert detail_def.event.sample_obs >= 756
    assert detail_def.event.n_triggers >= 10
    assert detail_def.n_60d >= 8
    assert detail_def.event.short_sample is False
    assert detail_def.low_sample_warning is None

    # Raise threshold so triggers drop < 10 -> short_sample MUST flip True even with 2400+ obs!
    lab_strict = re_dom.evaluate_event_lab(
        event_id="credit_stress_spike",
        spx=mkt["spx"],
        hy_oas=mkt["hy_oas"],
        baa10y=mkt["baa10y"],
        overrides=re_dom.EventParamOverrides(chg_20d_bp=120.0, pct_1y_min=95.0),
    )
    assert lab_strict.event.sample_obs >= 756
    assert lab_strict.event.n_triggers < 10
    assert lab_strict.event.short_sample is True
    assert lab_strict.low_sample_warning is not None
    assert lab_strict.exploratory_only is True

    # Lab override `credit_source="hy_oas"` selects HY_OAS (500 obs < 756 -> short_sample=True).
    lab_hy = re_dom.evaluate_event_lab(
        event_id="credit_stress_spike",
        spx=mkt["spx"],
        hy_oas=mkt["hy_oas"],
        baa10y=mkt["baa10y"],
        overrides=re_dom.EventParamOverrides(credit_source="hy_oas"),
    )
    assert lab_hy.event.source_used == "HY_OAS"
    assert lab_hy.applied_params["credit_source"] == "hy_oas"
    assert lab_hy.event.short_sample is True
    assert "HY_OAS" not in lab_hy.event.live_reading_zh


def test_overlay_total_return_parity_symmetric_fallback_and_all_cash_excess_sharpe() -> None:
    days = _trading_days(date(2016, 1, 4), 1600)
    # Steadily declining SPX below 200DMA after day 250 so `spx_below_200dma` holds 0% cash!
    spx_all_def: list[tuple[str, float]] = []
    spy_all_def: list[tuple[str, float]] = []
    px = 3000.0
    for i, d in enumerate(days):
        if i < 205:
            px = 3000.0
        else:
            px *= 0.9992  # continuously below 200DMA -> 100% defensive (0% equity / 100% cash)
        spx_all_def.append((d, px))
        spy_all_def.append((d, px * 0.1))

    spy_bars = _make_bars_from_closes(spy_all_def)
    us3m = [(d, 5.0) for d in days]
    divs = {days[i]: 1.25 for i in range(250, 1600, 63)}
    full_cov = tr.DividendCoverageWindow(synced_from=days[0], synced_to=days[-1])

    # A. Total-Return + US3M parity AND all-cash Excess Sharpe MUST NOT be > 20!
    res_tr = ro_dom.evaluate_risk_overlay(
        target="SPY",
        target_bars=spy_bars,
        target_dividends=divs,
        target_dividend_coverage=full_cov,
        us3m_fixings=us3m,
        spx=spx_all_def,
        rule="spx_below_200dma",
        defensive_exposure=0,
        exit_confirm_days=3,
        slippage_bps=0.0,
        range_key="5Y",  # last 1260 sessions -> already in defensive mode at start of 5Y!
    )
    assert res_tr.return_basis == "total_return"
    assert res_tr.cash_yield == "US3M"
    assert res_tr.degraded_to_price_only is False
    assert res_tr.fill_convention_used == "next_open"
    assert res_tr.overlay_metrics.avg_exposure_pct == 0.0
    assert res_tr.overlay_metrics.cagr_pct is not None and res_tr.overlay_metrics.cagr_pct > 4.5
    # CRITICAL: 100% cash earning 5% US3M has 0 excess return over US3M -> excess_sharpe == 0.0!
    assert res_tr.overlay_metrics.excess_sharpe == 0.0
    assert res_tr.overlay_metrics.calmar is None  # zero drawdown in pure cash -> Calmar is None
    assert res_tr.exploratory_only is True

    # B. Missing dividend coverage -> BOTH Overlay and Buy & Hold symmetrically degrade!
    res_deg = ro_dom.evaluate_risk_overlay(
        target="SPY",
        target_bars=spy_bars,
        target_dividends=divs,
        target_dividend_coverage=None,
        us3m_fixings=us3m,
        spx=spx_all_def,
        rule="spx_below_200dma",
        defensive_exposure=0,
        exit_confirm_days=3,
        slippage_bps=5.0,
        range_key="5Y",
    )
    assert res_deg.return_basis == "price_return_only"
    assert res_deg.cash_yield == "none"
    assert res_deg.degraded_to_price_only is True
    assert any("同步降级" in w for w in res_deg.warnings)
    # Benchmark final NAV is strictly higher under total_return (with dividends) than price-only!
    assert res_tr.series.benchmark_nav[-1] > res_deg.series.benchmark_nav[-1]
    assert res_deg.overlay_metrics.cagr_pct == 0.0  # 0% cash yield on all-cash degraded mode

    # C. Flat OHLC bars auto-fallback from next_open to next_close.
    flat_bars = _make_bars_from_closes(spy_all_def, flat_ohlc=True)
    res_flat = ro_dom.evaluate_risk_overlay(
        target="SPY",
        target_bars=flat_bars,
        target_dividends=divs,
        target_dividend_coverage=full_cov,
        us3m_fixings=us3m,
        spx=spx_all_def,
        rule="spx_below_200dma",
        defensive_exposure=50,
        range_key="5Y",
    )
    assert res_flat.fill_convention_used == "next_close"
    assert any("next_close" in w for w in res_flat.warnings)

    # D. VIX3M late-start clamps effective_start_date & emits coverage note + 3 eras on MAX.
    mkt = _make_long_synthetic_market(n=2000)
    vix3m_late = mkt["vix3m"][400:]  # starts 400 sessions later than SPY
    res_vix = ro_dom.evaluate_risk_overlay(
        target="SPY",
        target_bars=_make_bars_from_closes(mkt["spy"]),
        target_dividends={},
        target_dividend_coverage=tr.DividendCoverageWindow(
            synced_from=mkt["spy"][0][0], synced_to=mkt["spy"][-1][0]
        ),
        us3m_fixings=mkt["us3m"],
        spx=mkt["spx"],
        vix=mkt["vix"],
        vix3m=vix3m_late,
        rule="vix_backwardation",
        defensive_exposure=25,
        exit_confirm_days=2,
        slippage_bps=5.0,
        range_key="MAX",
    )
    assert res_vix.effective_start_date == vix3m_late[0][0]
    assert len(res_vix.era_breakdown) == 3
    assert [e.key for e in res_vix.era_breakdown] == ["early", "mid", "recent_5y"]
    assert any(vix3m_late[0][0] in note for note in res_vix.era_coverage_notes)


def test_pit_truncation_domain_event_detail_lab_and_overlay() -> None:
    mkt = _make_long_synthetic_market(n=900)
    cutoff = mkt["spx"][700][0]

    # Dramatically corrupt EVERY series strictly AFTER `cutoff`.
    spx_mut = [(d, v * 0.35 if d > cutoff else v) for d, v in mkt["spx"]]
    spy_mut = [(d, v * 0.35 if d > cutoff else v) for d, v in mkt["spy"]]
    vix_mut = [(d, 85.0 if d > cutoff else v) for d, v in mkt["vix"]]
    vix3m_mut = [(d, 40.0 if d > cutoff else v) for d, v in mkt["vix3m"]]
    baa_mut = [(d, 9.5 if d > cutoff else v) for d, v in mkt["baa10y"]]
    us3m_mut = [(d, 15.0 if d > cutoff else v) for d, v in mkt["us3m"]]

    d_base = re_dom.evaluate_event_detail(
        event_id="credit_stress_spike",
        spx=mkt["spx"],
        hy_oas=mkt["hy_oas"],
        baa10y=mkt["baa10y"],
        as_of=cutoff,
        range_key="MAX",
    )
    d_mut = re_dom.evaluate_event_detail(
        event_id="credit_stress_spike",
        spx=spx_mut,
        hy_oas=mkt["hy_oas"],
        baa10y=baa_mut,
        as_of=cutoff,
        range_key="MAX",
    )
    assert d_base == d_mut
    assert d_base.as_of == cutoff
    assert d_base.spx_series.dates[-1] == cutoff

    l_base = re_dom.evaluate_event_lab(
        event_id="panic_washout",
        spx=mkt["spx"],
        vix=mkt["vix"],
        as_of=cutoff,
        overrides=re_dom.EventParamOverrides(cooldown_days=15, spx_5d_drop_pct=-5.0, vix_min=24.0),
    )
    l_mut = re_dom.evaluate_event_lab(
        event_id="panic_washout",
        spx=spx_mut,
        vix=vix_mut,
        as_of=cutoff,
        overrides=re_dom.EventParamOverrides(cooldown_days=15, spx_5d_drop_pct=-5.0, vix_min=24.0),
    )
    assert l_base == l_mut

    cov = tr.DividendCoverageWindow(synced_from=mkt["spy"][0][0], synced_to=mkt["spy"][-1][0])
    ov_base = ro_dom.evaluate_risk_overlay(
        target="SPY",
        target_bars=_make_bars_from_closes(mkt["spy"]),
        target_dividends={},
        target_dividend_coverage=cov,
        us3m_fixings=mkt["us3m"],
        spx=mkt["spx"],
        vix=mkt["vix"],
        vix3m=mkt["vix3m"],
        baa10y=mkt["baa10y"],
        real10y=mkt["real10y"],
        us10y=mkt["us10y"],
        us2y=mkt["us2y"],
        rule="macro_caution_or_red",
        defensive_exposure=25,
        as_of=cutoff,
        range_key="MAX",
    )
    ov_mut = ro_dom.evaluate_risk_overlay(
        target="SPY",
        target_bars=_make_bars_from_closes(spy_mut),
        target_dividends={},
        target_dividend_coverage=cov,
        us3m_fixings=us3m_mut,
        spx=spx_mut,
        vix=vix_mut,
        vix3m=vix3m_mut,
        baa10y=baa_mut,
        real10y=mkt["real10y"],
        us10y=mkt["us10y"],
        us2y=mkt["us2y"],
        rule="macro_caution_or_red",
        defensive_exposure=25,
        as_of=cutoff,
        range_key="MAX",
    )
    assert ov_base == ov_mut
    assert ov_base.end_date == cutoff


def _seed_v25_db(db_path: Path, mkt: dict[str, list[tuple[str, float]]]) -> None:
    conn = db.connect(db_path)
    try:
        fetched = "2026-12-30T22:00:00+00:00"
        for sym, kind in (
            ("SPX", "index"),
            ("VIX", "index"),
            ("SPY", "etf"),
            ("QQQ", "etf"),
            ("RSP", "etf"),
            ("US10Y", "index"),
        ):
            store.upsert_instrument(conn, sym, kind, f"Synth {sym}")
        for sym in ("SPX", "VIX", "SPY", "QQQ", "RSP", "US10Y"):
            key = sym.lower()
            store.upsert_bars(
                conn, sym, _make_bars_from_closes(mkt[key]), source="synthetic", fetched_at=fetched
            )
        store.upsert_series(conn, "VIX3M", mkt["vix3m"], source="fred", fetched_at=fetched)
        store.upsert_series(conn, "HY_OAS", mkt["hy_oas"], source="fred", fetched_at=fetched)
        store.upsert_series(conn, "BAA10Y", mkt["baa10y"], source="fred", fetched_at=fetched)
        store.upsert_series(conn, "REAL10Y", mkt["real10y"], source="fred", fetched_at=fetched)
        store.upsert_series(conn, "US2Y", mkt["us2y"], source="fred", fetched_at=fetched)
        store.upsert_series(conn, "US3M", mkt["us3m"], source="fred", fetched_at=fetched)
        start_d = mkt["spy"][0][0]
        end_d = mkt["spy"][-1][0]
        for sym in ("SPY", "QQQ"):
            store.replace_dividends(
                conn,
                sym,
                start_d,
                end_d,
                [(mkt["spy"][300][0], 1.25)],
                "synthetic",
                fetched,
            )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()


def test_http_routes_validation_cache_pinning_and_no_breadth_sofr_leakage_in_overlay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mkt = _make_long_synthetic_market(n=900)
    db_file = tmp_path / "v25_lab.sqlite"
    _seed_v25_db(db_file, mkt)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    fixed_now = datetime(2026, 12, 30, 22, 0, tzinfo=UTC)
    main_app.dependency_overrides[get_now] = lambda: fixed_now

    assert memo.is_pinned_key("risk_signals:v1") is True
    assert memo.is_pinned_key("risk_signals:event:v1:panic_washout:MAX:live") is True

    try:
        with TestClient(main_app) as client:
            # 1) Unknown event_id -> 404; out-of-range params -> 422; invalid as_of -> 400.
            assert (
                client.get("/api/screens/risk-signals/events/nonexistent_event").status_code == 404
            )
            assert (
                client.get(
                    "/api/screens/risk-signals/lab/event?event_id=nonexistent_event"
                ).status_code
                == 404
            )
            assert (
                client.get(
                    "/api/screens/risk-signals/lab/event?event_id=panic_washout&cooldown_days=999"
                ).status_code
                == 422
            )
            assert (
                client.get(
                    "/api/screens/risk-signals/lab/event?event_id=panic_washout&vix_min=5"
                ).status_code
                == 422
            )
            assert (
                client.get(
                    "/api/screens/risk-signals/lab/overlay?defensive_exposure=33"
                ).status_code
                == 422
            )
            assert (
                client.get("/api/screens/risk-signals/lab/overlay?exit_confirm_days=0").status_code
                == 422
            )
            assert (
                client.get("/api/screens/risk-signals/events/panic_washout?as_of=bad").status_code
                == 400
            )

            # 2) Single-source parity: /risk-signals card == /risk-signals/events/{id}.event!
            r_main = client.get("/api/screens/risk-signals")
            assert r_main.status_code == 200, r_main.text
            main_evs = {e["id"]: e for e in r_main.json()["events"]}

            r_det = client.get("/api/screens/risk-signals/events/panic_washout?range=MAX")
            assert r_det.status_code == 200, r_det.text
            det_body = r_det.json()
            assert det_body["event"] == main_evs["panic_washout"]
            assert det_body["exploratory_only"] is False
            etag = r_det.headers.get("etag")
            assert etag is not None
            assert (
                client.get(
                    "/api/screens/risk-signals/events/panic_washout?range=MAX",
                    headers={"If-None-Match": etag},
                ).status_code
                == 304
            )

            # 3) Event Lab returns exploratory_only=True & respects overrides (no ETag memo).
            r_lab = client.get(
                "/api/screens/risk-signals/lab/event"
                "?event_id=panic_washout&spx_5d_drop_pct=-4.0&vix_min=20&cooldown_days=10"
            )
            assert r_lab.status_code == 200, r_lab.text
            lab_body = r_lab.json()
            assert lab_body["exploratory_only"] is True
            assert lab_body["applied_params"]["spx_5d_drop_pct"] == -4.0
            assert lab_body["applied_params"]["vix_min"] == 20.0
            assert lab_body["applied_params"]["cooldown_days"] == 10
            assert lab_body["event"]["n_triggers"] >= det_body["event"]["n_triggers"]

            # 4) Overlay Lab baseline before injecting extreme SOFR-IORB & breadth spikes.
            r_ov1 = client.get(
                "/api/screens/risk-signals/lab/overlay"
                "?target=SPY&rule=macro_caution_or_red&defensive_exposure=25&range=MAX"
            )
            assert r_ov1.status_code == 200, r_ov1.text
            ov1 = r_ov1.json()
            assert ov1["return_basis"] == "total_return"
            assert ov1["cash_yield"] == "US3M"
            assert ov1["exploratory_only"] is True

        # Inject extreme SOFR/IORB spike (+300bp) AND synthetic 5% breadth into SQLite/loader
        # -> MUST NOT alter Overlay Lab `macro_caution_or_red` (zero live-modifier leakage)!
        from app.screens import risk_signals as rs_screen

        conn = db.connect(db_file)
        try:
            fetched = "2026-12-30T23:00:00+00:00"
            days = [d for d, _ in mkt["spx"]]
            store.upsert_series(
                conn, "SOFR", [(d, 8.0) for d in days], source="fred", fetched_at=fetched
            )
            store.upsert_series(
                conn, "IORB", [(d, 5.0) for d in days], source="fred", fetched_at=fetched
            )
            store.bump_generation(conn)
            conn.commit()
        finally:
            conn.close()
        monkeypatch.setattr(
            rs_screen,
            "_load_extended_breadth_50ma",
            lambda _c, _l, *, as_of=None: {d: 5.0 for d in days if as_of is None or d <= as_of},
        )
        memo.clear()

        with TestClient(main_app) as client:
            r_ov2 = client.get(
                "/api/screens/risk-signals/lab/overlay"
                "?target=SPY&rule=macro_caution_or_red&defensive_exposure=25&range=MAX"
            )
            assert r_ov2.status_code == 200, r_ov2.text
            assert r_ov2.json() == ov1
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()


def test_v25_new_modules_zero_bare_if() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    for rel in (
        "backend/app/domain/risk_events.py",
        "backend/app/domain/risk_overlay.py",
        "backend/app/screens/risk_signals.py",
        "backend/app/screens/memo.py",
        "backend/app/screens/pillars.py",
        "backend/app/screens/radar.py",
        "sidecar/server.py",
        "sidecar/tb_client.py",
    ):
        tree = ast.parse((repo_root / rel).read_text(encoding="utf-8"))
        bare_ifs = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.If) and not n.orelse]
        assert bare_ifs == [], f"Bare if found in {rel} at lines {bare_ifs}"
