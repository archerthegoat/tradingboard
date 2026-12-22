"""Tests for v13 PR C: GEX-calibrated expected range envelopes (SPX, SPY, QQQ only)."""

from __future__ import annotations

import copy
import math
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.actions.watchlist import ensure_fixed
from app.data import store
from app.db import connect
from app.domain import volatility as vol_domain
from app.domain.bars import Bar
from app.main import app
from app.screens import market as market_screen
from app.screens import memo

NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


def _trading_days(count: int, end_day: date = date(2026, 11, 5)) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _make_ohlc(
    days: list[str],
    closes: list[float],
    *,
    spread_frac: float = 0.008,
) -> list[vol_domain.OhlcPoint]:
    out: list[vol_domain.OhlcPoint] = []
    for day, close in zip(days, closes, strict=True):
        out.append(
            vol_domain.OhlcPoint(
                date=day,
                open=close * (1.0 - spread_frac * 0.25),
                high=close * (1.0 + spread_frac),
                low=close * (1.0 - spread_frac),
                close=close,
            )
        )
    return out


def _synth_prices(n: int, start: float = 5000.0) -> list[float]:
    closes = [start]
    for i in range(1, n):
        # Deterministic oscillation with both positive and negative returns across horizons.
        ret = 0.006 * math.sin(i * 0.73) + 0.002 * math.cos(i * 1.91)
        closes.append(closes[-1] * (1.0 + ret))
    return closes


def test_gex_regime_reexport_and_raw_unrounded_classification():
    assert market_screen.GexRegime is vol_domain.GexRegime
    assert market_screen.classify_gex_regime is vol_domain.classify_gex_regime
    assert vol_domain.classify_gex_regime(None) == "unavailable"
    assert vol_domain.classify_gex_regime(float("nan")) == "unavailable"
    assert vol_domain.classify_gex_regime(-0.001) == "negative_amplifying"
    assert vol_domain.classify_gex_regime(0.0) == "neutral"
    assert vol_domain.classify_gex_regime(0.9999) == "neutral"
    assert vol_domain.classify_gex_regime(1.0) == "positive_dampening"


def test_expected_range_exact_math_and_anchors():
    days = _trading_days(220)
    closes = _synth_prices(220, 5000.0)
    bars = _make_ohlc(days, closes, spread_frac=0.007)
    iv_series = [(d, 16.0 + 2.0 * math.sin(i * 0.2)) for i, d in enumerate(days)]
    # All observations strictly in positive_dampening (>= $1B).
    gex_series = [(d, 2_500_000_000.0) for d in days]
    vix1d_series = [(d, 20.0) for d in days]

    res = vol_domain.expected_range_envelope(
        symbol="SPX",
        label="标普500指数",
        bars=bars,
        iv_series=iv_series,
        iv_key="VIX",
        gex_series=gex_series,
        vix1d_series=vix1d_series,
        include_prior_check=True,
    )
    assert res is not None
    assert res.symbol == "SPX"
    assert res.as_of == days[-1]
    assert res.gex_regime == "positive_dampening"
    assert res.gex_value_bn == 2.5
    assert res.basis == vol_domain.EXPECTED_RANGE_BASIS

    # Independent verification of 1D and 5D quantiles.
    anchor_close = closes[-1]
    iv_last = iv_series[-1][1]
    for h_days, div in ((1, math.sqrt(252.0)), (5, math.sqrt(52.0))):
        h = next(item for item in res.horizons if item.horizon_days == h_days)
        raw_sigma = iv_last / div
        assert h.raw_sigma_pct == pytest.approx(round(raw_sigma, 2), abs=1e-9)
        assert h.raw_1sigma.low == pytest.approx(
            round(anchor_close * (1.0 - raw_sigma / 100.0), 2), abs=0.01
        )
        assert h.raw_1sigma.high == pytest.approx(
            round(anchor_close * (1.0 + raw_sigma / 100.0), 2), abs=0.01
        )
        signed_z: list[float] = []
        for idx in range(len(closes) - h_days):
            r_pct = (closes[idx + h_days] / closes[idx] - 1.0) * 100.0
            signed_z.append(r_pct / (iv_series[idx][1] / div))
        abs_z = sorted(abs(z) for z in signed_z)
        signed_sorted = sorted(signed_z)

        def q(vals: list[float], p: float) -> float:
            pos = p * (len(vals) - 1)
            lo = math.floor(pos)
            hi = math.ceil(pos)
            return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)

        assert h.calibrated is True
        assert h.regime_obs_count == len(closes) - h_days
        assert h.z_p68 == pytest.approx(round(q(abs_z, 0.6827), 3), abs=1e-9)
        assert h.z_p80 == pytest.approx(round(q(abs_z, 0.80), 3), abs=1e-9)
        assert h.z_p90 == pytest.approx(round(q(abs_z, 0.90), 3), abs=1e-9)
        assert h.q16_z == pytest.approx(round(q(signed_sorted, 0.1587), 3), abs=1e-9)
        assert h.q84_z == pytest.approx(round(q(signed_sorted, 0.8413), 3), abs=1e-9)
        assert h.hist_in_1sigma_pct == pytest.approx(
            round(100.0 * sum(1 for z in abs_z if z <= 1.0) / len(abs_z), 1), abs=1e-9
        )
        assert h.hist_in_1_5sigma_pct == pytest.approx(
            round(100.0 * sum(1 for z in abs_z if z <= 1.5) / len(abs_z), 1), abs=1e-9
        )
        assert h.gex_band_68 is not None
        assert h.gex_band_68.low == pytest.approx(
            round(anchor_close * (1.0 + q(signed_sorted, 0.1587) * raw_sigma / 100.0), 2),
            abs=0.01,
        )
        assert h.gex_band_68.high == pytest.approx(
            round(anchor_close * (1.0 + q(signed_sorted, 0.8413) * raw_sigma / 100.0), 2),
            abs=0.01,
        )
        assert h.gex_tail_90 is not None
        assert h.gex_tail_90.low == pytest.approx(
            round(anchor_close * (1.0 - q(abs_z, 0.90) * raw_sigma / 100.0), 2),
            abs=0.01,
        )
        assert h.gex_tail_90.high == pytest.approx(
            round(anchor_close * (1.0 + q(abs_z, 0.90) * raw_sigma / 100.0), 2),
            abs=0.01,
        )
        if h_days == 1:
            assert h.event_1d_iv_key == "VIX1D"
            assert h.event_1d_sigma_pct == pytest.approx(
                round(20.0 / math.sqrt(252.0), 2), abs=1e-9
            )
        else:
            assert h.event_1d_iv_key is None
            assert h.event_1d_sigma_pct is None

    # Structure anchors: EMA20 seeded at SMA20, MA50, MA200, Wilder ATR14 %.
    ema = sum(closes[:20]) / 20.0
    k = 2.0 / 21.0
    for c in closes[20:]:
        ema = c * k + ema * (1.0 - k)
    assert res.anchors.ema20 == pytest.approx(round(ema, 2), abs=1e-9)
    assert res.anchors.ma50 == pytest.approx(round(sum(closes[-50:]) / 50.0, 2), abs=1e-9)
    assert res.anchors.ma200 == pytest.approx(round(sum(closes[-200:]) / 200.0, 2), abs=1e-9)
    assert res.anchors.atr14_pct is not None and res.anchors.atr14_pct > 0.0


def test_strict_as_of_truncation_and_prior_1d_check_anti_lookahead():
    days = _trading_days(120)
    closes = _synth_prices(120, 500.0)
    bars = _make_ohlc(days, closes)
    iv_series = [(d, 18.0) for d in days]
    gex_series = [(d, -1_500_000_000.0) for d in days]
    vix1d_series = [(d, 22.0) for d in days]

    cutoff = days[-6]
    base = vol_domain.expected_range_envelope(
        symbol="SPY",
        label="标普500 ETF",
        bars=bars,
        iv_series=iv_series,
        iv_key="VIX",
        gex_series=gex_series,
        vix1d_series=vix1d_series,
        as_of=cutoff,
    )
    assert base is not None
    assert base.as_of == cutoff

    # Mutate ALL bars, IV, GEX, VIX1D strictly after `cutoff`.
    mutated_bars = [
        replace(b, close=b.close * 3.0, high=b.close * 3.5, low=b.close * 2.5)
        if b.date > cutoff
        else b
        for b in bars
    ]
    mutated_iv = [(d, 99.0 if d > cutoff else v) for d, v in iv_series]
    mutated_gex = [(d, 9_000_000_000.0 if d > cutoff else v) for d, v in gex_series]
    mutated_vix1d = [(d, 88.0 if d > cutoff else v) for d, v in vix1d_series]

    after_mut = vol_domain.expected_range_envelope(
        symbol="SPY",
        label="标普500 ETF",
        bars=mutated_bars,
        iv_series=mutated_iv,
        iv_key="VIX",
        gex_series=mutated_gex,
        vix1d_series=mutated_vix1d,
        as_of=cutoff,
    )
    assert after_mut == base

    # Strict prior_1d_check anti-lookahead: mutating bar `t` (close/high/low), IV `t`, GEX `t`
    # MUST NOT alter `t-1` bounds/source/prior_as_of.
    today = days[-1]
    t_base = vol_domain.expected_range_envelope(
        symbol="SPY",
        label="标普500 ETF",
        bars=bars,
        iv_series=iv_series,
        iv_key="VIX",
        gex_series=gex_series,
        vix1d_series=vix1d_series,
    )
    assert t_base is not None and t_base.prior_1d_check is not None

    shock_bars = list(bars)
    shock_bars[-1] = vol_domain.OhlcPoint(
        date=today,
        open=closes[-2],
        high=closes[-2] * 1.15,
        low=closes[-2] * 0.85,
        close=closes[-2] * 1.12,
    )
    shock_iv = list(iv_series)
    shock_iv[-1] = (today, 75.0)
    shock_gex = list(gex_series)
    shock_gex[-1] = (today, 8_000_000_000.0)
    shock_vix1d = list(vix1d_series)
    shock_vix1d[-1] = (today, 90.0)

    t_shock = vol_domain.expected_range_envelope(
        symbol="SPY",
        label="标普500 ETF",
        bars=shock_bars,
        iv_series=shock_iv,
        iv_key="VIX",
        gex_series=shock_gex,
        vix1d_series=shock_vix1d,
    )
    assert t_shock is not None and t_shock.prior_1d_check is not None
    assert t_shock.prior_1d_check.prior_as_of == t_base.prior_1d_check.prior_as_of
    assert t_shock.prior_1d_check.band_source == t_base.prior_1d_check.band_source
    assert t_shock.prior_1d_check.band_low == t_base.prior_1d_check.band_low
    assert t_shock.prior_1d_check.band_high == t_base.prior_1d_check.band_high
    assert t_shock.prior_1d_check.status == "upper_exceed"
    assert t_shock.prior_1d_check.intraday_breach == "both"

    # Lower exceed + missing OHLC -> intraday_breach == "unknown".
    drop_bars = list(bars)
    drop_bars[-1] = vol_domain.OhlcPoint(date=today, close=closes[-2] * 0.90, high=None, low=None)
    t_drop = vol_domain.expected_range_envelope(
        symbol="SPY",
        label="标普500 ETF",
        bars=drop_bars,
        iv_series=iv_series,
        iv_key="VIX",
        gex_series=gex_series,
    )
    assert t_drop is not None and t_drop.prior_1d_check is not None
    assert t_drop.prior_1d_check.status == "lower_exceed"
    assert t_drop.prior_1d_check.intraday_breach == "unknown"


def test_insufficient_obs_negative_zero_gex_and_missing_inputs():
    days = _trading_days(55)
    closes = _synth_prices(55, 400.0)
    bars = _make_ohlc(days, closes)
    iv_series = [(d, 20.0) for d in days]
    # Negative tiny GEX that rounds to 0.0 must still classify as negative_amplifying, never -0.0!
    gex_series = [(d, -1_000_000.0) for d in days]

    res = vol_domain.expected_range_envelope(
        symbol="QQQ",
        label="纳指100 ETF",
        bars=bars,
        iv_series=iv_series,
        iv_key="VXN",
        gex_series=gex_series,
        gex_proxy="SM_SPX_GEX",
    )
    assert res is not None
    assert res.gex_regime == "negative_amplifying"
    assert res.gex_value_bn == 0.0
    assert math.copysign(1.0, res.gex_value_bn) > 0.0
    for h in res.horizons:
        assert h.calibrated is False
        assert h.gex_band_68 is None
        assert h.gex_tail_90 is None
        assert h.calibration_note is not None and "样本不足" in h.calibration_note
        assert h.raw_1sigma.low < res.close < h.raw_1sigma.high
    assert res.prior_1d_check is not None
    assert res.prior_1d_check.band_source == "raw_1sigma"

    # Zero GEX allowed (classifies as neutral).
    res_zero = vol_domain.expected_range_envelope(
        symbol="SPX",
        label="标普500指数",
        bars=bars,
        iv_series=iv_series,
        iv_key="VIX",
        gex_series=[(d, 0.0) for d in days],
    )
    assert res_zero is not None
    assert res_zero.gex_regime == "neutral"
    assert res_zero.gex_value_bn == 0.0

    # Stale GEX (> 2 spot sessions behind anchor_day) -> unavailable, uncalibrated.
    stale_gex = [(d, 3_000_000_000.0) for d in days[:-3]]
    res_stale_gex = vol_domain.expected_range_envelope(
        symbol="SPX",
        label="标普500指数",
        bars=bars,
        iv_series=iv_series,
        iv_key="VIX",
        gex_series=stale_gex,
    )
    assert res_stale_gex is not None
    assert res_stale_gex.gex_regime == "unavailable"
    assert res_stale_gex.gex_value_bn is None
    assert res_stale_gex.gex_as_of is None
    assert all(not h.calibrated for h in res_stale_gex.horizons)

    # Stale IV (> 2 spot sessions behind anchor_day) -> returns None.
    assert (
        vol_domain.expected_range_envelope(
            symbol="SPX",
            label="标普500指数",
            bars=bars,
            iv_series=iv_series[:-3],
            iv_key="VIX",
            gex_series=gex_series,
        )
        is None
    )

    # Trailing 2-session IV fallback works and honestly exposes iv_as_of.
    res_lag1_iv = vol_domain.expected_range_envelope(
        symbol="SPX",
        label="标普500指数",
        bars=bars,
        iv_series=iv_series[:-1],
        iv_key="VIX",
        gex_series=gex_series,
    )
    assert res_lag1_iv is not None
    assert res_lag1_iv.iv_as_of == days[-2]


def test_volatility_screen_returns_only_spx_spy_qqq_and_no_iwm(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "v13_expected_ranges.sqlite"
    days = _trading_days(90)
    stamp = NOW.isoformat(timespec="seconds")
    conn = connect(db_path)
    try:
        ensure_fixed(conn, NOW)
        for sym, start in (("SPX", 5000.0), ("SPY", 500.0), ("QQQ", 450.0), ("IWM", 210.0)):
            prices = _synth_prices(len(days), start)
            bars = [
                Bar(d, p * 0.998, p * 1.006, p * 0.994, p, 1_000_000.0)
                for d, p in zip(days, prices, strict=True)
            ]
            store.upsert_bars(conn, sym, bars, "synthetic", stamp)
        store.upsert_series(conn, "CBOE_VIX", [(d, 17.5) for d in days], "cboe", stamp)
        store.upsert_series(conn, "CBOE_VXN", [(d, 22.0) for d in days], "cboe", stamp)
        store.upsert_series(conn, "CBOE_VIX1D", [(d, 14.0) for d in days], "cboe", stamp)
        store.upsert_series(
            conn,
            "SM_SPX_GEX",
            [(d, 2_200_000_000.0) for d in days],
            "squeezemetrics",
            stamp,
        )
        conn.commit()
    finally:
        conn.close()

    memo.clear()
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    with TestClient(app) as client:
        res = client.get("/api/screens/volatility")
    assert res.status_code == 200
    body = res.json()
    er = body["expected_ranges"]
    assert er is not None
    assert [s["symbol"] for s in er["symbols"]] == ["SPX", "SPY", "QQQ"]
    assert all(s["symbol"] != "IWM" for s in er["symbols"])

    by_sym = {s["symbol"]: s for s in er["symbols"]}
    assert by_sym["SPX"]["iv_key"] == "VIX"
    assert by_sym["SPX"]["gex_proxy"] is None
    assert by_sym["SPX"]["horizons"][0]["event_1d_iv_key"] == "VIX1D"
    assert by_sym["SPY"]["iv_key"] == "VIX"
    assert by_sym["SPY"]["gex_proxy"] is None
    assert by_sym["QQQ"]["iv_key"] == "VXN"
    assert by_sym["QQQ"]["gex_proxy"] == "SM_SPX_GEX"
    assert by_sym["QQQ"]["horizons"][0]["event_1d_iv_key"] is None
    assert by_sym["SPX"]["prior_1d_check"] is not None
    # Verify expected_ranges is None when empty DB has no core index/ETF data.
    assert copy.deepcopy(by_sym["SPX"]["horizons"][0]["calibrated"]) is True

    empty_db = tmp_path / "empty.sqlite"
    c2 = connect(empty_db)
    try:
        ensure_fixed(c2, NOW)
        c2.commit()
    finally:
        c2.close()
    memo.clear()
    monkeypatch.setenv("TRADINGBOARD_DB", str(empty_db))
    with TestClient(app) as client:
        empty_body = client.get("/api/screens/volatility").json()
    assert empty_body["expected_ranges"] is None
