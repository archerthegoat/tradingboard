"""Wave 2C-2 tests: Sector Stretch & Volatility Scorecard and Page 1 empirical risk calibration.

100% synthetic offline fixtures (zero real holdings, zero network, zero touches to real SQLite).
Covers:
- Pure domain formulas (`ext50_pct`, `ext200_pct`, `sigma_200d`, `rv20_pct`, `rv20_rv60_ratio`,
  `rel63_pct`) and O(n) sliding-window numerical accuracy against `statistics.pstdev`/`stdev`.
- Exact warm-up boundaries (21/50/61/64/200 bars and 252-observation rank thresholds).
- Strict `as_of` point-in-time truncation invariance (including custom baskets pre-truncation B1).
- Custom 2026 basket disclosure (`MEM/OPTX/SERV/AIDC`), full-membership rank gating (B4),
  `evidence_status == "descriptive_only"`, and naming red lines.
- Page 1 objective risk label calibration, 27-state characterization invariance (`key`/`level`/
  `stance`), empirical provenance constants for VIX/VIX3M inversion, and `SPY`/`QQQ` 200DMA parity
  with `/api/screens/breadth`.
"""

from __future__ import annotations

import itertools
import math
import random
import statistics
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.data import store
from app.db import connect
from app.deps import get_now
from app.domain import risk, sectors
from app.domain.bars import Bar
from app.main import app
from app.screens import market as market_screen_mod
from app.screens import memo
from app.screens import sectors as sectors_screen_mod
from app.universe import BASKET_MEMBERS

NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


def _dates(n: int, start: str = "2024-01-01") -> list[str]:
    base = date.fromisoformat(start)
    return [(base + timedelta(days=i)).isoformat() for i in range(n)]


def _series(values: list[float], start: str = "2024-01-01") -> list[tuple[str, float]]:
    return list(zip(_dates(len(values), start), values, strict=True))


def _seed_bars(
    conn,
    symbol: str,
    dates_list: list[str],
    values: list[float],
    kind: str = "etf",
    volume: float = 1_000_000.0,
) -> None:
    store.upsert_instrument(conn, symbol, kind, symbol)
    bars = [Bar(d, v, v, v, v, volume) for d, v in zip(dates_list, values, strict=True)]
    store.upsert_bars(conn, symbol, bars, "synthetic", "2026-11-06T00:00:00+00:00")


def _seed_series(conn, key: str, dates_list: list[str], values: list[float]) -> None:
    store.upsert_series(
        conn,
        key,
        list(zip(dates_list, values, strict=True)),
        "synthetic",
        "2026-11-06T00:00:00+00:00",
    )


@pytest.fixture
def env(tmp_path: Path, monkeypatch) -> tuple[TestClient, Path]:
    db_path = tmp_path / "wave2c2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    memo.clear()
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as client:
        yield client, db_path
    app.dependency_overrides.clear()
    memo.clear()


# --- Pure domain math & numerical accuracy --------------------------------------------------


def test_stretch_scorecard_exact_formulas_and_sliding_accuracy():
    rng = random.Random(20261204)
    n = 600
    # Large price level (~5000+) exercises shifted variance stability against cancellation.
    asset_vals = [5000.0]
    spy_vals = [500.0]
    for _ in range(n - 1):
        asset_vals.append(asset_vals[-1] * math.exp(rng.gauss(0.0004, 0.014)))
        spy_vals.append(spy_vals[-1] * math.exp(rng.gauss(0.0003, 0.009)))

    asset = _series(asset_vals)
    spy = _series(spy_vals)
    sc = sectors.stretch_scorecard(asset, spy)

    assert sc.evidence_status == "descriptive_only"
    assert sc.stale is False
    assert sc.obs_days == n
    assert sc.history_start == asset[0][0]
    assert sc.rank_basis_start == asset[0][0]
    assert sc.as_of == asset[-1][0]
    assert sc.rank_null_reason is None
    assert sc.is_custom_basket is False
    assert sc.basket_caveat is None

    # Exact reference values via stdlib statistics
    last = asset_vals[-1]
    ma50 = statistics.fmean(asset_vals[-50:])
    ma200 = statistics.fmean(asset_vals[-200:])
    sd200 = statistics.pstdev(asset_vals[-200:])
    expected_ext50 = (last / ma50 - 1.0) * 100.0
    expected_ext200 = (last / ma200 - 1.0) * 100.0
    expected_sigma = (last - ma200) / sd200

    lrets = [math.log(asset_vals[i] / asset_vals[i - 1]) for i in range(1, n)]
    sd20 = statistics.stdev(lrets[-20:])
    sd60 = statistics.stdev(lrets[-60:])
    expected_rv20 = sd20 * math.sqrt(252.0) * 100.0
    expected_rv_ratio = sd20 / sd60
    expected_rel63 = ((last / asset_vals[-64]) - (spy_vals[-1] / spy_vals[-64])) * 100.0

    assert sc.ext50_pct == pytest.approx(round(expected_ext50, 2), abs=1e-9)
    assert sc.ext200_pct == pytest.approx(round(expected_ext200, 2), abs=1e-9)
    assert sc.sigma_200d == pytest.approx(round(expected_sigma, 2), abs=1e-9)
    assert sc.rv20_pct == pytest.approx(round(expected_rv20, 2), abs=1e-9)
    assert sc.rv20_rv60_ratio == pytest.approx(round(expected_rv_ratio, 3), abs=1e-9)
    assert sc.rel63_pct == pytest.approx(round(expected_rel63, 2), abs=1e-9)
    assert sc.rel63_as_of == asset[-1][0]
    # Exact parity with legacy sectors.relative when calendars are aligned
    assert sc.rel63_pct == pytest.approx(round(sectors.relative(asset, spy, 63) or 0.0, 2))

    # All four percentile ranks must lie strictly within (0, 100) via mid-rank
    for rank_val in (
        sc.ext50_pct_rank,
        sc.ext200_pct_rank,
        sc.sigma_200d_pct_rank,
        sc.rv20_pct_rank,
    ):
        assert rank_val is not None
        assert 0.0 < rank_val < 100.0

    assert sc.ext50_obs == n - 49
    assert sc.ext200_obs == n - 199
    assert sc.sigma_200d_obs == n - 199
    assert sc.rv20_obs == n - 20


def test_flat_and_near_constant_series_numerical_stability():
    # IEEE-754 non-power-of-two constant price (100.1) checks shifted recompute parity.
    flat = _series([100.1] * 500)
    spy = _series([100.0] * 500)
    sc = sectors.stretch_scorecard(flat, spy)
    assert sc.ext50_pct == 0.0
    assert sc.ext200_pct == 0.0
    assert sc.ext50_pct_rank == 50.0
    assert sc.ext200_pct_rank == 50.0
    assert sc.sigma_200d is None  # std200 == 0 -> honestly None
    assert sc.sigma_200d_pct_rank is None
    assert sc.rv20_pct == 0.0
    assert sc.rv20_pct_rank == 50.0
    assert sc.rv20_rv60_ratio is None  # rv60 == 0 -> honestly None

    # Near-constant large price level must still match statistics.pstdev closely.
    near_const = [10000.0 + (0.001 if i % 2 == 0 else -0.001) for i in range(500)]
    sc2 = sectors.stretch_scorecard(_series(near_const), spy)
    ref_mean = statistics.fmean(near_const[-200:])
    ref_sd = statistics.pstdev(near_const[-200:])
    assert sc2.sigma_200d == pytest.approx(round((near_const[-1] - ref_mean) / ref_sd, 2))


def test_exact_warmup_and_minimum_percentile_window_boundaries():
    vals = [100.0 + 0.2 * i + (1.0 if i % 3 == 0 else -0.5) for i in range(460)]
    spy = _series([100.0 + 0.1 * i for i in range(460)])

    # 21 bars: rv20_pct is independently available; rv20/rv60, ext50, ext200, rel63 are None.
    sc21 = sectors.stretch_scorecard(_series(vals[:21]), spy[:21])
    assert sc21.rv20_pct is not None
    assert sc21.rv20_rv60_ratio is None
    assert sc21.ext50_pct is None
    assert sc21.ext200_pct is None
    assert sc21.sigma_200d is None
    assert sc21.rel63_pct is None
    assert sc21.rv20_pct_rank is None
    assert sc21.rank_null_reason == "insufficient_obs"

    # 61 bars: rv20_rv60_ratio and ext50_pct available; rel63 needs 64 bars; ext200 needs 200.
    sc61 = sectors.stretch_scorecard(_series(vals[:61]), spy[:61])
    assert sc61.ext50_pct is not None
    assert sc61.rv20_pct is not None
    assert sc61.rv20_rv60_ratio is not None
    assert sc61.rel63_pct is None
    assert sc61.ext200_pct is None

    # 271 vs 272 bars -> rv20_obs crosses 252
    sc271 = sectors.stretch_scorecard(_series(vals[:271]), spy[:271])
    sc272 = sectors.stretch_scorecard(_series(vals[:272]), spy[:272])
    assert (sc271.rv20_obs, sc271.rv20_pct_rank) == (251, None)
    assert sc272.rv20_obs == 252 and sc272.rv20_pct_rank is not None
    assert sc272.ext50_pct_rank is None

    # 300 vs 301 bars -> ext50_obs crosses 252
    sc300 = sectors.stretch_scorecard(_series(vals[:300]), spy[:300])
    sc301 = sectors.stretch_scorecard(_series(vals[:301]), spy[:301])
    assert (sc300.ext50_obs, sc300.ext50_pct_rank) == (251, None)
    assert sc301.ext50_obs == 252 and sc301.ext50_pct_rank is not None
    assert sc301.ext200_pct_rank is None

    # 450 vs 451 bars -> ext200_obs & sigma_200d_obs cross 252
    sc450 = sectors.stretch_scorecard(_series(vals[:450]), spy[:450])
    sc451 = sectors.stretch_scorecard(_series(vals[:451]), spy[:451])
    assert (sc450.ext200_obs, sc450.ext200_pct_rank, sc450.sigma_200d_pct_rank) == (251, None, None)
    assert sc450.rank_null_reason == "insufficient_obs"
    assert sc451.ext200_obs == 252
    assert sc451.ext200_pct_rank is not None
    assert sc451.sigma_200d_pct_rank is not None
    assert sc451.rank_null_reason is None


def test_invalid_price_never_stitches_across_window_and_calendar_lag_is_flagged():
    vals = [100.0 + 0.1 * i for i in range(460)]
    spy = _series([100.0 + 0.05 * i for i in range(460)])

    corrupted = list(vals)
    corrupted[-5] = -10.0  # Invalid non-positive close inside trailing 20/50/200 windows
    sc_bad = sectors.stretch_scorecard(_series(corrupted), spy)
    assert sc_bad.ext50_pct is None
    assert sc_bad.ext200_pct is None
    assert sc_bad.sigma_200d is None
    assert sc_bad.rv20_pct is None
    assert sc_bad.rv20_rv60_ratio is None
    assert sc_bad.rank_null_reason == "invalid_price"

    # Lagging ETF calendar (1 session behind SPY)
    lagged = _series(vals[:-1])
    sc_lag = sectors.stretch_scorecard(lagged, spy)
    assert sc_lag.stale is True
    assert sc_lag.as_of == lagged[-1][0]
    assert sc_lag.rel63_as_of == lagged[-1][0]
    expected_aligned = ((vals[-2] / vals[-65]) - (spy[-2][1] / spy[-65][1])) * 100.0
    assert sc_lag.rel63_pct == pytest.approx(round(expected_aligned, 2))


def test_point_in_time_truncation_invariance_domain_and_baskets(tmp_path: Path, monkeypatch):
    rng = random.Random(99)
    n = 520
    all_dates = _dates(n, start="2024-06-01")

    def gen_path(start_px: float, drift: float, vol: float) -> list[float]:
        out = [start_px]
        for _ in range(n - 1):
            out.append(out[-1] * math.exp(rng.gauss(drift, vol)))
        return out

    spy_vals = gen_path(400.0, 0.0003, 0.009)
    xlk_vals = gen_path(200.0, 0.0005, 0.013)
    # Custom basket AIDC members: CRWV lists late (day 360) to verify B1 (no future leakage!).
    nbis_vals = gen_path(30.0, 0.0007, 0.025)
    orcl_vals = gen_path(120.0, 0.0004, 0.015)
    crwv_vals = gen_path(45.0, 0.0006, 0.03)[360:]

    # 1. Domain-level randomized cutoff invariance (including weekend non-trading date)
    asset_full = list(zip(all_dates, xlk_vals, strict=True))
    spy_full = list(zip(all_dates, spy_vals, strict=True))
    for cut_idx in (120, 280, 350, 470, 500):
        cut = all_dates[cut_idx]
        s_from_full = sectors.stretch_scorecard(asset_full, spy_full, as_of=cut)
        s_from_trunc = sectors.stretch_scorecard(
            asset_full[: cut_idx + 1], spy_full[: cut_idx + 1], as_of=cut
        )
        assert s_from_full == s_from_trunc

    # 2. Screen-level B1 invariance: full DB (future CRWV IPO at day 360) vs cut DB (<= day 300)
    cut_day = all_dates[300]
    full_db = tmp_path / "full.sqlite"
    cut_db = tmp_path / "cut.sqlite"

    c_full = connect(full_db)
    try:
        _seed_bars(c_full, "SPY", all_dates, spy_vals)
        _seed_bars(c_full, "XLK", all_dates, xlk_vals)
        _seed_bars(c_full, "NBIS", all_dates, nbis_vals, kind="stock")
        _seed_bars(c_full, "EQIX", all_dates, orcl_vals, kind="stock")
        _seed_bars(c_full, "DLR", all_dates, orcl_vals, kind="stock")
        _seed_bars(c_full, "IREN", all_dates, nbis_vals, kind="stock")
        _seed_bars(c_full, "APLD", all_dates, orcl_vals, kind="stock")
        _seed_bars(c_full, "CIFR", all_dates, nbis_vals, kind="stock")
        _seed_bars(c_full, "CRWV", all_dates[360:], crwv_vals, kind="stock")
        c_full.commit()
    finally:
        c_full.close()

    c_cut = connect(cut_db)
    try:
        _seed_bars(c_cut, "SPY", all_dates[:301], spy_vals[:301])
        _seed_bars(c_cut, "XLK", all_dates[:301], xlk_vals[:301])
        _seed_bars(c_cut, "NBIS", all_dates[:301], nbis_vals[:301], kind="stock")
        _seed_bars(c_cut, "EQIX", all_dates[:301], orcl_vals[:301], kind="stock")
        _seed_bars(c_cut, "DLR", all_dates[:301], orcl_vals[:301], kind="stock")
        _seed_bars(c_cut, "IREN", all_dates[:301], nbis_vals[:301], kind="stock")
        _seed_bars(c_cut, "APLD", all_dates[:301], orcl_vals[:301], kind="stock")
        _seed_bars(c_cut, "CIFR", all_dates[:301], nbis_vals[:301], kind="stock")
        c_cut.commit()
    finally:
        c_cut.close()

    memo.clear()
    ro_full = connect(full_db, readonly=True)
    ro_cut = connect(cut_db, readonly=True)
    try:
        screen_full_at_cut = sectors_screen_mod.read_screen(ro_full, NOW, as_of=cut_day)
        screen_cut_at_cut = sectors_screen_mod.read_screen(ro_cut, NOW, as_of=cut_day)
    finally:
        ro_full.close()
        ro_cut.close()

    assert screen_full_at_cut.as_of == cut_day
    assert screen_full_at_cut.model_dump() == screen_cut_at_cut.model_dump()

    # At cut_day (before CRWV existed), AIDC must have incomplete membership -> null ranks (B4)
    themes = next(g for g in screen_full_at_cut.groups if g.key == "themes")
    aidc = next(r for r in themes.rows if r.symbol == "AIDC")
    assert aidc.stretch is not None
    assert aidc.stretch.is_custom_basket is True
    assert aidc.stretch.basket_caveat == sectors.CUSTOM_BASKET_CAVEAT
    assert aidc.stretch.ext50_pct is not None  # raw descriptive stretch still computed
    assert aidc.stretch.ext50_pct_rank is None  # rank strictly gated on full membership
    assert aidc.stretch.rank_null_reason == "incomplete_basket_membership"

    # At full horizon (day 519), CRWV only has 160 bars (< 252), so AIDC ranks stay None (B4)!
    ro_full2 = connect(full_db, readonly=True)
    try:
        screen_latest = sectors_screen_mod.read_screen(ro_full2, NOW, as_of=None)
    finally:
        ro_full2.close()
    themes_latest = next(g for g in screen_latest.groups if g.key == "themes")
    aidc_latest = next(r for r in themes_latest.rows if r.symbol == "AIDC")
    assert aidc_latest.stretch is not None
    assert aidc_latest.stretch.rank_basis_start == all_dates[360]
    assert aidc_latest.stretch.ext50_pct_rank is None
    assert aidc_latest.stretch.rv20_pct_rank is None


def test_sectors_api_evidence_status_custom_baskets_and_naming_red_lines(env):
    client, db_path = env
    n = 480
    ds = _dates(n, start="2024-06-01")
    conn = connect(db_path)
    try:
        _seed_bars(conn, "SPY", ds, [400.0 + 0.1 * i for i in range(n)])
        _seed_bars(
            conn, "XLK", ds, [200.0 + 0.15 * i + (1.0 if i % 4 == 0 else 0.0) for i in range(n)]
        )
        for sym in BASKET_MEMBERS["AIDC"]:
            _seed_bars(conn, sym, ds[-120:], [50.0 + 0.2 * i for i in range(120)], kind="stock")
        conn.commit()
    finally:
        conn.close()

    res = client.get("/api/screens/sectors")
    assert res.status_code == 200
    body = res.json()
    assert body["evidence_status"] == "descriptive_only"
    assert body["stretch_version"] == sectors.STRETCH_VERSION
    assert body["stretch_min_obs"] == sectors.STRETCH_MIN_PCT_OBS

    all_rows = {r["symbol"]: r for g in body["groups"] for r in g["rows"]}
    # Every custom basket carries explicit flag & exact honest caveat
    for basket_sym in ("MEM", "OPTX", "SERV", "AIDC"):
        st = all_rows[basket_sym]["stretch"]
        assert st["is_custom_basket"] is True
        assert st["basket_caveat"] == "2026 篮子 · 仅描述现状（含选股幸存者偏差，不作历史预测）"
        assert st["evidence_status"] == "descriptive_only"

    # Non-basket ETF carries full ranks with 480 bars and is_custom_basket=False
    xlk_st = all_rows["XLK"]["stretch"]
    assert xlk_st["is_custom_basket"] is False
    assert xlk_st["basket_caveat"] is None
    assert xlk_st["ext50_pct_rank"] is not None
    assert xlk_st["ext200_pct_rank"] is not None
    assert xlk_st["sigma_200d_pct_rank"] is not None
    assert xlk_st["rv20_pct_rank"] is not None

    # Naming red line: zero predictive/fragility terms in payload keys or descriptive text
    raw_text = res.text.lower()
    for forbidden in ("fragility", "崩盘", "预警", "逃顶"):
        assert forbidden not in raw_text

    # Memo v2 reuse check: read_screen shares exact cached entry with HTTP route
    entries_after_http, _ = memo.stats()
    ro = connect(db_path, readonly=True)
    try:
        cached_screen = sectors_screen_mod.read_screen(ro, NOW)
    finally:
        ro.close()
    entries_after_read, _ = memo.stats()
    assert entries_after_read == entries_after_http
    assert cached_screen.evidence_status == "descriptive_only"


# --- Page 1 risk label calibration & characterization tests -----------------------------------


def test_risk_conclude_characterization_preserves_keys_levels_and_stance():
    assert risk.RISK_VERSION == "v2"
    states: tuple[risk.State, ...] = ("normal", "alert", "high", "unknown")
    expected_keys = {
        "calm",
        "vol_shock",
        "trend_weak",
        "correction",
        "credit_stress",
        "risk_off",
        "unknown",
    }
    seen_keys: set[str] = set()

    for trend, vol, credit in itertools.product(states, repeat=3):
        c = risk.conclude(trend, vol, credit)
        seen_keys.add(c.key)
        assert c.key in expected_keys
        if "unknown" in (trend, vol, credit):
            assert (c.key, c.level) == ("unknown", "unknown")
        elif credit != "normal" and trend != "normal" and vol != "normal":
            assert (c.key, c.level) == ("risk_off", "high")
            assert "当前已出现同步压力（非前瞻降仓信号）" in c.note
            assert market_screen_mod.STANCE_BY_CONCLUSION[c.key] == "保持保守"
        elif credit != "normal":
            assert (c.key, c.level) == ("credit_stress", "high")
            assert "当前已出现同步压力（非前瞻降仓信号）" in c.note
            assert market_screen_mod.STANCE_BY_CONCLUSION[c.key] == "保持保守"
        elif trend != "normal" and vol != "normal":
            assert (c.key, c.level) == ("correction", "alert")
            assert market_screen_mod.STANCE_BY_CONCLUSION[c.key] == "保持保守"
        elif trend != "normal":
            assert (c.key, c.level) == ("trend_weak", "alert")
            assert market_screen_mod.STANCE_BY_CONCLUSION[c.key] == "保持保守"
        elif vol != "normal":
            assert (c.key, c.level) == ("vol_shock", "alert")
            assert market_screen_mod.STANCE_BY_CONCLUSION[c.key] == "保持保守"
        else:
            assert (c.key, c.level) == ("calm", "normal")
            assert market_screen_mod.STANCE_BY_CONCLUSION[c.key] == "可以主动做"

    assert seen_keys == expected_keys


def test_vix_term_provenance_constants_match_calibrated_copy():
    p = risk.VIX_TERM_TAIL_PROVENANCE
    assert p.study_id == "events-v2-17y-preregistered"
    assert p.sample_n == 925
    assert p.oos_sample_n == 504
    assert (p.lift_low, p.lift_high) == (3.2, 4.6)
    assert (
        "次日尾部波动放大状态（实证次日 -2% 风险放大约 3.2×–4.6×）"
        in risk.VIX_TERM_INVERSION_SUMMARY
    )
    assert f"n={p.sample_n}/{p.eval_days}" in risk.VIX_TERM_INVERSION_READING_NOTE
    assert (
        f"{p.base_rate_pct:.1f}% → {p.cond_rate_pct:.1f}%" in risk.VIX_TERM_INVERSION_READING_NOTE
    )


def test_market_api_calibrated_copy_and_spy_qqq_200dma_parity_with_breadth(env):
    client, db_path = env
    n = 260
    ds = _dates(n, start="2025-01-01")
    conn = connect(db_path)
    try:
        _seed_bars(conn, "SPX", ds, [5000.0 + 2.0 * i for i in range(n)], kind="index")
        _seed_bars(conn, "SPY", ds, [500.0 + 0.2 * i for i in range(n)])
        # QQQ ends below its 200DMA to verify `above_ma200 == False`
        qqq_vals = [480.0] * (n - 5) + [420.0] * 5
        _seed_bars(conn, "QQQ", ds, qqq_vals)
        _seed_bars(conn, "VIX", ds, [15.0] * (n - 1) + [28.0], kind="index")
        _seed_series(conn, "VIX3M", ds, [20.0] * n)
        _seed_series(conn, "HY_OAS", ds, [3.0] * (n - 1) + [5.5])
        conn.commit()
    finally:
        conn.close()

    m_res = client.get("/api/screens/market")
    b_res = client.get("/api/screens/breadth")
    assert m_res.status_code == 200
    assert b_res.status_code == 200
    m_body = m_res.json()
    b_body = b_res.json()

    # Calibrated credit_stress note
    assert m_body["summary"]["conclusion"]["key"] == "credit_stress"
    assert m_body["summary"]["conclusion"]["level"] == "high"
    assert "当前已出现同步压力（非前瞻降仓信号）" in m_body["summary"]["conclusion"]["note"]

    # Calibrated VIX/VIX3M reading & chart notes + calibrated credit chart note
    cards = {c["key"]: c for g in m_body["groups"] for c in g["cards"]}
    charts = {c["key"]: c for c in m_body["charts"]}
    assert "次日尾部波动放大状态（实证次日 -2% 风险放大约 3.2×–4.6×）" in cards["VIX_RATIO"]["note"]
    assert "次日尾部波动放大状态（实证次日 -2% 风险放大约 3.2×–4.6×）" in charts["vix"]["note"]
    assert "当前已出现同步压力（非前瞻降仓信号）" in charts["credit"]["note"]
    assert "晚周期警告" not in charts["credit"]["note"]

    # Exact parity between Page 1 `trend_benchmarks` and Page 2 `breadth.indices`
    tb_by_sym = {b["symbol"]: b for b in m_body["trend_benchmarks"]}
    br_by_sym = {idx["symbol"]: idx for idx in b_body["indices"]}
    assert list(tb_by_sym) == ["SPY", "QQQ"]
    for sym in ("SPY", "QQQ"):
        assert tb_by_sym[sym]["as_of"] == br_by_sym[sym]["as_of"]
        assert tb_by_sym[sym]["close"] == br_by_sym[sym]["close"]
        assert tb_by_sym[sym]["vs_ma200"] == br_by_sym[sym]["vs_ma200"]
    assert tb_by_sym["SPY"]["above_ma200"] is True
    assert tb_by_sym["QQQ"]["above_ma200"] is False
