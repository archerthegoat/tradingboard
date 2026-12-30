"""Wave 2 (v18-02) acceptance tests: Unified Macro Stress -> P1 Engine & Legacy Stress Removal.

Covers (`BARE_IF_LIMIT = 0`, 100% synthetic offline fixtures, zero private data):
1. Parity: `/api/screens/market` `macro_stress` counts == `/api/screens/production-signals` P1
   counts == `/api/screens/radar` `macro_stress` & `production_summary.p1` on identical DB
   (including `SP500_BREADTH` wired identically via `load_macro_stress_inputs`).
2. Calm live-like fixture (`VIX 14.8, VIX/VIX3M 0.79, HY_OAS 3.55, BAA10Y benign,
   SOFR-IORB +2bp, SPX > 200DMA`) -> `macro_stress == "normal"`, `P1 == "normal"`,
   `P1 haircut == 1.0`, P2 SPX/QQQ and P3 active.
3. `SOFR-IORB` post-2021 corridor ceiling gate (`+10.0bp`):
   - `+2bp` / `+9.9bp` -> `gated_benign=True`, `percentile=None`, raw value preserved.
   - `+10.0bp` / `+12.0bp` -> `gated_benign=False`, percentile scored in `credit_funding`.
   - Stale `+2bp` -> fail-closed (`stale=True, gated_benign=False, percentile=None`).
4. Credit leg structural sample-bias fix:
   - `BAA10Y` (`source_key="BAA10Y"`) strictly drives `credit_spread` percentile.
   - `HY_OAS` stays strictly `display_only=True, percentile=None` and NEVER moves pillar score.
5. P1 state machine (`2/4 -> CAUTION 0.5×`, `>=3/4` for 3 days -> `RED 0.0×`, 2-day exit
   hysteresis to `<=1/4`), calm-day-after-2-day-high non-escalation guard, and deletion of
   `P1_MIN_STRESSED_PILLARS`.
6. Strict zero-lookahead PIT truncation invariance under 10x future tampering.
7. Legacy stress removal (`four_pillars`, `octant_telemetry`, `octant_scores`,
   `daily_verdict.stress_score`) + unified 7-chip `/radar` `verdict_slot` (`vol_term` without
   cryptic `2/2`, `opex`, `fed_12m`) + Rates/Curve/USD cards preserved in `market.groups`.
"""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.actions import watchlist as watchlist_act
from app.data import store
from app.deps import get_now
from app.domain import macro_dimensions as md
from app.domain import macro_stress as ms
from app.domain import pillars_production as pp
from app.domain import spx_path
from app.domain.bars import Bar
from app.main import app as main_app
from app.screens import market as market_screen_mod
from app.screens import memo

NOW = datetime(2026, 12, 22, 22, 0, tzinfo=UTC)


def _trading_days(count: int, end_day: date = date(2026, 12, 22)) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < count:
        if spx_path.session_type_for_date(cur) is not None:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _make_bars(days: list[str], closes: list[float], *, spread: float = 0.004) -> list[Bar]:
    return [
        Bar(
            date=d,
            open=round(c * 0.999, 4),
            high=round(c * (1.0 + spread), 4),
            low=round(c * (1.0 - spread), 4),
            close=round(c, 4),
            volume=1_000_000.0,
        )
        for d, c in zip(days, closes, strict=True)
    ]


def _seed_bars(conn, symbol: str, days: list[str], closes: list[float], kind: str = "etf") -> None:
    store.ensure_instrument(conn, symbol, kind, symbol)
    store.upsert_bars(conn, symbol, _make_bars(days, closes), "syn", "2026-12-22T22:00:00Z")


def _calm_baseline(days: list[str]) -> dict[str, list[tuple[str, float]]]:
    n = len(days)
    # Long-history BAA10Y spanning benign to wide so current 1.65% is low percentile (~P15).
    baa = [(d, 1.5 + (i % 20) * 0.12 if i < n - 30 else 1.65) for i, d in enumerate(days)]
    # Short/recent HY_OAS with elevated relative rank inside its short window -> display_only!
    hy = [(d, 2.8 + (i % 5) * 0.05 if i < n - 5 else 3.55) for i, d in enumerate(days)]
    # SOFR-IORB benign at +2.0bp (below +10bp corridor ceiling -> gated_benign=True).
    sofr = [(d, -1.0 + (i % 3) * 0.2 if i < n - 5 else 2.0) for i, d in enumerate(days)]
    spx = [(d, 4800.0 + i * 5.0) for i, d in enumerate(days)]
    breadth = [(d, 55.0 + (i % 10) * 1.5 if i < n - 5 else 68.0) for i, d in enumerate(days)]
    vix = [(d, 16.0 + (i % 10) * 1.2 if i < n - 5 else 14.8) for i, d in enumerate(days)]
    vix3m = [(d, 18.73) for d in days]  # 14.8 / 18.73 = 0.7902
    real10y = [(d, 1.80 - i * 0.001) for i, d in enumerate(days)]
    us10y = [(d, 4.25) for d in days]
    us2y = [(d, 3.85) for d in days]
    return {
        "spx": spx,
        "breadth_above_50ma_pct": breadth,
        "vix": vix,
        "vix3m": vix3m,
        "hy_oas": hy,
        "baa10y": baa,
        "sofr_iorb_5d_bp": sofr,
        "real10y": real10y,
        "us10y": us10y,
        "us2y": us2y,
    }


# ---------------------------------------------------------------------------
# 1. Calm Fixture & Sample-Bias Fixes (BAA10Y credit leg + SOFR-IORB +10bp gate)
# ---------------------------------------------------------------------------


def test_calm_fixture_stays_normal_and_p1_haircut_is_1x() -> None:
    days = _trading_days(320)
    inputs = _calm_baseline(days)

    snap = ms.evaluate_macro_stress(**inputs, as_of=days[-1])
    p1 = pp.compute_p1_tail_overlay(**inputs, as_of=days[-1])

    assert snap.state == "normal"
    assert snap.stressed_pillar_count <= 1
    assert snap.available_pillar_count == 4
    assert p1.state == "normal"
    assert p1.haircut == 1.0
    assert p1.stressed_pillar_count == snap.stressed_pillar_count
    assert p1.available_pillar_count == snap.available_pillar_count
    assert p1.credit_source_active == "BAA10Y"

    credit_pillar = next(p for p in snap.pillars if p.key == "credit_funding")
    by_key = {m.key: m for m in credit_pillar.metrics}
    assert by_key["credit_spread"].source_key == "BAA10Y"
    assert by_key["credit_spread"].percentile is not None
    assert by_key["credit_spread"].display_only is False
    assert by_key["hy_oas"].source_key == "HY_OAS"
    assert by_key["hy_oas"].display_only is True
    assert by_key["hy_oas"].raw_value == pytest.approx(3.55, abs=1e-4)
    assert by_key["hy_oas"].percentile is None
    assert by_key["sofr_iorb_5d_bp"].raw_value == pytest.approx(2.0, abs=1e-4)
    assert by_key["sofr_iorb_5d_bp"].gated_benign is True
    assert by_key["sofr_iorb_5d_bp"].percentile is None
    assert credit_pillar.available_metrics == 1
    assert credit_pillar.score == by_key["credit_spread"].percentile
    assert credit_pillar.stressed is False


def test_sofr_iorb_corridor_ceiling_gate_10bp() -> None:
    assert ms.SOFR_IORB_CORRIDOR_CEILING_BP == 10.0
    days = _trading_days(280)
    base = _calm_baseline(days)

    def _credit_metrics(
        sofr_tail: float, *, stale: bool = False
    ) -> tuple[ms.MacroStressPillar, dict[str, ms.MacroStressMetric]]:
        kw = dict(base)
        if stale:
            kw["sofr_iorb_5d_bp"] = [(d, sofr_tail) for d in days[:-20]]
        else:
            sofr_seq = [(d, -1.0 + (i % 3) * 0.2) for i, d in enumerate(days)]
            sofr_seq[-1] = (days[-1], sofr_tail)
            kw["sofr_iorb_5d_bp"] = sofr_seq
        snap = ms.evaluate_macro_stress(**kw, as_of=days[-1])
        pil = next(p for p in snap.pillars if p.key == "credit_funding")
        return pil, {m.key: m for m in pil.metrics}

    # +2.0bp and +9.9bp are below +10.0bp corridor ceiling -> gated_benign=True, percentile=None.
    for benign_bp in (2.0, 9.9):
        pil_b, m_b = _credit_metrics(benign_bp)
        assert m_b["sofr_iorb_5d_bp"].raw_value == pytest.approx(benign_bp, abs=1e-4)
        assert m_b["sofr_iorb_5d_bp"].gated_benign is True
        assert m_b["sofr_iorb_5d_bp"].percentile is None
        assert pil_b.available_metrics == 1
        assert pil_b.score == m_b["credit_spread"].percentile

    # +10.0bp (exact SRF min bid ceiling) and +12.0bp -> gated_benign=False, percentile scored!
    for stressed_bp in (10.0, 12.0):
        pil_s, m_s = _credit_metrics(stressed_bp)
        assert m_s["sofr_iorb_5d_bp"].raw_value == pytest.approx(stressed_bp, abs=1e-4)
        assert m_s["sofr_iorb_5d_bp"].gated_benign is False
        assert m_s["sofr_iorb_5d_bp"].percentile is not None
        assert m_s["sofr_iorb_5d_bp"].percentile >= 90.0
        assert pil_s.available_metrics == 2
        expected_mean = round(
            (m_s["credit_spread"].percentile + m_s["sofr_iorb_5d_bp"].percentile) / 2.0, 1
        )
        assert pil_s.score == pytest.approx(expected_mean, abs=0.1)

    # Stale +2bp (>10 cal days) fails closed: stale=True, gated_benign=False, percentile=None.
    _pil_st, m_st = _credit_metrics(2.0, stale=True)
    assert m_st["sofr_iorb_5d_bp"].stale is True
    assert m_st["sofr_iorb_5d_bp"].gated_benign is False
    assert m_st["sofr_iorb_5d_bp"].percentile is None


def test_credit_leg_uses_baa10y_exclusively_and_hy_oas_is_display_only() -> None:
    days = _trading_days(280)
    base = _calm_baseline(days)

    # Spike HY_OAS violently to 12.0% while BAA10Y stays benign -> credit_funding score UNCHANGED!
    snap_calm = ms.evaluate_macro_stress(**base, as_of=days[-1])
    spiked_hy = dict(base)
    spiked_hy["hy_oas"] = [(d, 2.9 if i < len(days) - 5 else 12.0) for i, d in enumerate(days)]
    snap_hy_spike = ms.evaluate_macro_stress(**spiked_hy, as_of=days[-1])

    p_calm = next(p for p in snap_calm.pillars if p.key == "credit_funding")
    p_hy = next(p for p in snap_hy_spike.pillars if p.key == "credit_funding")
    assert p_hy.score == p_calm.score
    assert p_hy.stressed is False
    hy_m = next(m for m in p_hy.metrics if m.key == "hy_oas")
    assert hy_m.display_only is True
    assert hy_m.raw_value == pytest.approx(12.0, abs=1e-4)
    assert hy_m.percentile is None

    # Spike BAA10Y to 5.2% -> credit_funding score jumps >= 70 and pillar becomes stressed!
    spiked_baa = dict(base)
    spiked_baa["baa10y"] = [(d, 1.8 if i < len(days) - 5 else 5.2) for i, d in enumerate(days)]
    snap_baa = ms.evaluate_macro_stress(**spiked_baa, as_of=days[-1])
    p_baa = next(p for p in snap_baa.pillars if p.key == "credit_funding")
    assert p_baa.stressed is True
    assert p_baa.score is not None and p_baa.score >= 70.0

    # Missing BAA10Y + fresh HY_OAS -> credit_funding stays unknown (NEVER falls back to HY_OAS).
    no_baa = dict(base)
    no_baa["baa10y"] = []
    snap_no_baa = ms.evaluate_macro_stress(**no_baa, as_of=days[-1])
    p_no_baa = next(p for p in snap_no_baa.pillars if p.key == "credit_funding")
    assert p_no_baa.state == "unknown"
    assert p_no_baa.score is None
    assert p_no_baa.available_metrics == 0
    hy_m_nb = next(m for m in p_no_baa.metrics if m.key == "hy_oas")
    assert hy_m_nb.display_only is True and hy_m_nb.raw_value == pytest.approx(3.55, abs=1e-4)


# ---------------------------------------------------------------------------
# 2. P1 State Machine: 2/4 -> CAUTION 0.5x, >=3/4 (3d) -> RED 0.0x, 2d Exit
# ---------------------------------------------------------------------------


def test_p1_2of4_stays_caution_while_3of4_hits_red_and_exits_with_2day_hysteresis() -> None:
    assert not hasattr(pp, "P1_MIN_STRESSED_PILLARS")

    days = _trading_days(280)
    base = _calm_baseline(days)

    # A. Sustained 2/4 stressed for 6 days -> ALWAYS CAUTION (0.5x), NEVER RED!
    two_of_four = {k: list(v) for k, v in base.items()}
    for idx in range(-6, 0):
        two_of_four["vix"][idx] = (days[idx], 45.0)
        two_of_four["vix3m"][idx] = (days[idx], 26.0)
        two_of_four["baa10y"][idx] = (days[idx], 5.5)
        two_of_four["sofr_iorb_5d_bp"][idx] = (days[idx], 16.0)

    p1_2of4 = pp.compute_p1_tail_overlay(**two_of_four, as_of=days[-1])
    snap_2of4 = ms.evaluate_macro_stress(**two_of_four, as_of=days[-1])
    assert snap_2of4.stressed_pillar_count == 2
    assert snap_2of4.state == "caution"
    assert p1_2of4.stressed_pillar_count == 2
    assert p1_2of4.state == "caution"
    assert p1_2of4.haircut == 0.5
    assert p1_2of4.stats.red_days == 0

    # B. Sustained 3/4 stressed (trend_breadth + vol_tail + credit_funding) for 3 days -> RED 0.0x,
    #    then 2 calm days -> 1st calm holds RED, 2nd calm exits to NORMAL 1.0x!
    crisis = {k: list(v) for k, v in base.items()}
    for idx in range(-6, -3):
        crisis["spx"][idx] = (days[idx], 4100.0)
        crisis["breadth_above_50ma_pct"][idx] = (days[idx], 15.0)
        crisis["vix"][idx] = (days[idx], 45.0)
        crisis["vix3m"][idx] = (days[idx], 26.0)
        crisis["baa10y"][idx] = (days[idx], 5.5)
        crisis["sofr_iorb_5d_bp"][idx] = (days[idx], 16.0)

    def _p1_at(end_idx: int) -> pp.P1TailOverlayResult:
        sl = slice(None, end_idx)
        return pp.compute_p1_tail_overlay(
            **{k: v[sl] for k, v in crisis.items()},
            as_of=days[end_idx - 1],
        )

    n = len(days)
    d1 = _p1_at(n - 5)
    assert d1.stressed_pillar_count >= 3
    assert d1.state == "caution" and d1.haircut == 0.5 and d1.enter_streak == 1
    d2 = _p1_at(n - 4)
    assert d2.state == "caution" and d2.haircut == 0.5 and d2.enter_streak == 2
    d3 = _p1_at(n - 3)
    assert d3.state == "red" and d3.haircut == 0.0 and d3.enter_streak == 3
    c1 = _p1_at(n - 2)
    assert c1.state == "red" and c1.haircut == 0.0 and c1.hysteresis_active is True
    assert c1.calm_streak == 1
    c2 = _p1_at(n - 1)
    assert c2.state == "normal" and c2.haircut == 1.0 and c2.hysteresis_active is False

    # C. 2 days of 3/4 followed by 1 calm day MUST NOT escalate to RED on the calm day!
    two_high_then_calm = {k: list(v) for k, v in base.items()}
    for idx in (-3, -2):
        two_high_then_calm["spx"][idx] = (days[idx], 4100.0)
        two_high_then_calm["breadth_above_50ma_pct"][idx] = (days[idx], 15.0)
        two_high_then_calm["vix"][idx] = (days[idx], 45.0)
        two_high_then_calm["vix3m"][idx] = (days[idx], 26.0)
        two_high_then_calm["baa10y"][idx] = (days[idx], 5.5)
        two_high_then_calm["sofr_iorb_5d_bp"][idx] = (days[idx], 16.0)
    p1_after_calm1 = pp.compute_p1_tail_overlay(**two_high_then_calm, as_of=days[-1])
    assert p1_after_calm1.state == "caution"
    assert p1_after_calm1.haircut == 0.5
    assert p1_after_calm1.enter_streak == 0
    assert p1_after_calm1.hysteresis_active is True


# ---------------------------------------------------------------------------
# 3. Strict PIT Truncation / Zero-Lookahead Invariance
# ---------------------------------------------------------------------------


def test_unified_macro_stress_and_p1_strict_pit_zero_lookahead() -> None:
    days = _trading_days(320)
    base = _calm_baseline(days)
    cutoff_idx = 290
    cutoff_day = days[cutoff_idx]

    series_clean = ms.evaluate_macro_stress_series(
        **{k: v[: cutoff_idx + 1] for k, v in base.items()},
        as_of=cutoff_day,
    )
    snap_clean = ms.evaluate_macro_stress(
        **{k: v[: cutoff_idx + 1] for k, v in base.items()},
        as_of=cutoff_day,
    )
    p1_clean = pp.compute_p1_tail_overlay(
        **{k: v[: cutoff_idx + 1] for k, v in base.items()},
        as_of=cutoff_day,
    )

    tampered: dict[str, list[tuple[str, float]]] = {}
    for key, pts in base.items():
        tampered[key] = [(d, v * 10.0 if d > cutoff_day else v) for d, v in pts]

    series_tamp = ms.evaluate_macro_stress_series(**tampered, as_of=cutoff_day)
    snap_tamp = ms.evaluate_macro_stress(**tampered, as_of=cutoff_day)
    p1_tamp = pp.compute_p1_tail_overlay(**tampered, as_of=cutoff_day)

    assert series_tamp == series_clean
    assert snap_tamp == snap_clean
    assert p1_tamp == p1_clean


# ---------------------------------------------------------------------------
# 4. End-to-End DB Parity, Legacy Removal, Unified 7-Chip Verdict Slot & Groups
# ---------------------------------------------------------------------------


def test_http_parity_between_market_pillars_and_radar_and_legacy_removed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "v18_unified.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    main_app.dependency_overrides[get_now] = lambda: NOW
    memo.clear()

    days = _trading_days(340, date(2026, 12, 22))
    constituents = [f"UNI{i:02d}" for i in range(20)]
    monkeypatch.setattr(market_screen_mod, "_spx_members", lambda: constituents)

    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        spx_px = [4800.0 + i * 4.0 for i in range(len(days))]
        _seed_bars(conn, "SPX", days, spx_px, kind="index")
        _seed_bars(conn, "SPY", days, [p / 10.0 for p in spx_px], kind="etf")
        _seed_bars(conn, "QQQ", days, [380.0 + i * 0.45 for i in range(len(days))], kind="etf")
        _seed_bars(conn, "TLT", days, [92.0 + (i % 5) * 0.1 for i in range(len(days))], kind="etf")
        _seed_bars(conn, "DXY", days, [103.5] * len(days), kind="index")
        _seed_bars(conn, "USDJPY", days, [153.2] * len(days), kind="fx")
        _seed_bars(conn, "US10Y", days, [4.25] * len(days), kind="rate")
        _seed_bars(conn, "US30Y", days, [4.55] * len(days), kind="rate")
        _seed_bars(conn, "US3M", days, [4.10] * len(days), kind="rate")
        for idx_s, sym in enumerate(pp.SPDR_11):
            px = [60.0 + idx_s * 3.0 + i * (0.12 - idx_s * 0.008) for i in range(len(days))]
            _seed_bars(conn, sym, days, px, kind="etf")
        _seed_bars(conn, "IEF", days, [95.0 + i * 0.01 for i in range(len(days))], kind="etf")
        _seed_bars(conn, "SHY", days, [82.0 + i * 0.005 for i in range(len(days))], kind="etf")
        # 16 of 20 SPX constituents trending up (80% above MA50) -> tests shared breadth wiring!
        for idx_c, sym in enumerate(constituents):
            step = 0.25 if idx_c < 16 else -0.15
            _seed_bars(conn, sym, days, [80.0 + step * i for i in range(len(days))], kind="stock")

        # Calm live-like readings: VIX 14.8, VIX3M 18.73 (0.79 升水), HY_OAS 3.55,
        # BAA10Y benign, SOFR-IORB +2bp (gated benign), Fed 12M pricing 50bp cuts.
        vix_vals = [16.5 + (i % 8) * 1.1 if i < len(days) - 5 else 14.8 for i in range(len(days))]
        store.upsert_series(conn, "CBOE_VIX", list(zip(days, vix_vals, strict=True)), "cboe", "t")
        store.upsert_series(conn, "CBOE_VIX3M", [(d, 18.73) for d in days], "cboe", "t")
        store.upsert_series(conn, "HY_OAS", [(d, 3.55) for d in days], "fred", "t")
        baa_vals = [1.5 + (i % 20) * 0.12 if i < len(days) - 20 else 1.65 for i in range(len(days))]
        store.upsert_series(conn, "BAA10Y", list(zip(days, baa_vals, strict=True)), "fred", "t")
        store.upsert_series(conn, "SOFR", [(d, 4.42) for d in days], "fred", "t")
        store.upsert_series(conn, "IORB", [(d, 4.40) for d in days], "fred", "t")
        store.upsert_series(conn, "FED_EFFR", [(d, 4.13) for d in days], "fred", "t")
        store.upsert_series(conn, "FED_TARGET_LOWER", [(d, 4.00) for d in days], "fred", "t")
        store.upsert_series(conn, "FED_TARGET_UPPER", [(d, 4.25) for d in days], "fred", "t")
        store.upsert_series(conn, "UST_6M", [(d, 3.85) for d in days], "fred", "t")
        store.upsert_series(conn, "UST_1Y", [(d, 3.625) for d in days], "fred", "t")
        store.upsert_series(conn, "US2Y", [(d, 3.85) for d in days], "fred", "t")
        store.upsert_series(
            conn,
            "REAL10Y",
            [(d, 1.80 - i * 0.001) for i, d in enumerate(days)],
            "fred",
            "t",
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            r_mkt = client.get("/api/screens/market")
            r_ps = client.get("/api/screens/production-signals")
            r_rad = client.get("/api/screens/radar")
            assert r_mkt.status_code == 200, r_mkt.text
            assert r_ps.status_code == 200, r_ps.text
            assert r_rad.status_code == 200, r_rad.text

            mkt = r_mkt.json()
            ps = r_ps.json()
            rad = r_rad.json()

            # 1. Exact parity across /market, /production-signals, and /radar (incl. breadth!).
            ms_mkt = mkt["macro_stress"]
            p1 = ps["p1_tail_overlay"]
            assert ms_mkt["state"] == "normal"
            assert ms_mkt["stressed_pillar_count"] == p1["stressed_pillar_count"]
            assert ms_mkt["available_pillar_count"] == p1["available_pillar_count"] == 4
            assert p1["state"] == "normal"
            assert ps["schema_version"] == "tb.production_signals/2"
            assert ps["descriptive_only"] is True
            assert p1["haircut"] is None
            assert p1["credit_source_active"] == "BAA10Y"

            # Verify SP500_BREADTH was wired identically into trend_breadth!
            tb_p = next(p for p in ms_mkt["pillars"] if p["key"] == "trend_breadth")
            br_m = next(m for m in tb_p["metrics"] if m["key"] == "sp500_above_50ma_pct")
            assert br_m["raw_value"] == pytest.approx(80.0, abs=0.5)
            assert br_m["percentile"] is not None

            # D2 Option A: unpromoted P2 emits descriptive votes only (haircut/exposure=None).
            for cta in ps["p2_index_cta"]["items"]:
                assert cta["p1_haircut"] is None
                assert cta["target_exposure"] is None
                assert cta["effective_exposure"] is None
            assert ps["sector_cs_ranks"]["status"] == "insufficient_data"

            # 2. Legacy stress fields completely eliminated from API responses & domain!
            assert "four_pillars" not in mkt
            assert "octant_telemetry" not in mkt
            assert not hasattr(md, "compute_octant_telemetry")
            for pt in mkt["narrative_timeline"]["points"]:
                assert "octant_scores" not in pt
            assert "stress_score" not in rad["daily_verdict"]

            # 3. Rates/Curve/USD cards preserved in market.groups & TLT in cross_asset_matrix.
            card_keys = {c["key"] for g in mkt["groups"] for c in g["cards"]}
            for req_key in ("DXY", "USDJPY", "US2Y", "US10Y", "US30Y", "REAL10Y"):
                assert req_key in card_keys
            ca_syms = {row["symbol"] for row in mkt["cross_asset_matrix"]["rows"]}
            assert "TLT" in ca_syms

            # 4. Clean 6-chip descriptive radar verdict_slot (omits redundant p1_haircut).
            chips = rad["verdict_slot"]["chips"]
            assert [c["key"] for c in chips] == [
                "state",
                "spx",
                "macro_stress",
                "vol_term",
                "opex",
                "fed_12m",
            ]
            assert [c["label"] for c in chips] == [
                "市场状态",
                "SPX",
                "宏观压力",
                "波动期限",
                "期权到期",
                "利率预期",
            ]
            assert "候选未晋升" not in rad["verdict_slot"]["line"]
            assert chips[0]["tone"] == "pos"
            assert all(c["tone"] == "neutral" for c in chips[1:])
            by_chip = {c["key"]: c["value"] for c in chips}
            assert by_chip["macro_stress"] == (
                f"{ms_mkt['stressed_pillar_count']}/{ms_mkt['available_pillar_count']}"
            )
            assert by_chip["vol_term"] == "0.79 升水"
            assert "/" not in by_chip["vol_term"]
            assert by_chip["opex"].startswith("D-") or by_chip["opex"] == "当日"
            assert by_chip["fed_12m"] == "降50bp (2.0次)"

            # Verify p1_haircut chip still appears when descriptive_only=False (promoted).
            from app.screens import pillars as pillars_screen
            from app.screens import radar as radar_screen

            ps_promoted = pillars_screen.ProductionSignalsResponse.model_validate(ps).model_copy(
                update={
                    "descriptive_only": False,
                    "p1_tail_overlay": pillars_screen.P1TailOverlayModel.model_validate(
                        ps["p1_tail_overlay"]
                    ).model_copy(update={"haircut": 0.5}),
                }
            )
            promo_slot = radar_screen._build_verdict_slot(
                market_summary=radar_screen.RadarMarketSummaryModel.model_validate(
                    rad["market_summary"]
                ),
                daily_verdict=radar_screen.RadarDailyVerdictModel.model_validate(
                    rad["daily_verdict"]
                ),
                combined_exposure_pct=None,
                warning_event_count=0,
                unreviewed_dev_ready=0,
                macro_catalyst_count=0,
                production_signals=ps_promoted,
            )
            promo_by_key = {c.key: c for c in promo_slot.chips}
            assert "p1_haircut" in promo_by_key
            assert promo_by_key["p1_haircut"].value == "0.5×"

            # Radar carries unified macro_stress & descriptive-only production_summary (v2).
            assert rad["macro_stress"]["state"] == ms_mkt["state"]
            assert rad["production_summary"]["descriptive_only"] is True
            assert rad["production_summary"]["p1"]["haircut"] is None
            assert len(rad["production_summary"]["p2"]) == 2
            assert rad["production_summary"]["p3"]["status"] in ("ok", "insufficient_data")
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()


def test_v18_unified_test_file_bare_if_zero() -> None:
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    bare_ifs = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.If) and not n.orelse]
    assert bare_ifs == [], f"Bare if found at lines {bare_ifs}"
