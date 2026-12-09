"""Offline synthetic unit tests for `domain.resilience` (`resilience-v1`).

100% synthetic symbols and fixtures (zero real holdings, zero network, zero touches to real DB).
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from app.domain import resilience as res
from app.domain.bars import Bar


def _trading_dates(n: int, start: str = "2024-01-02") -> list[str]:
    cur = date.fromisoformat(start)
    out: list[str] = []
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _bars_with_hl_spread(
    dates: list[str],
    closes: list[float],
    *,
    spread_pct: float = 0.005,
    opens: list[float] | None = None,
) -> list[Bar]:
    out: list[Bar] = []
    for i, (d, c) in enumerate(zip(dates, closes, strict=True)):
        o = opens[i] if opens is not None else c
        hi = max(c, o) * (1.0 + spread_pct)
        lo = min(c, o) * (1.0 - spread_pct)
        out.append(Bar(d, o, hi, lo, c, 1_000_000.0))
    return out


def _build_spx_pullback_scenario(
    *,
    warmup: int = 81,
    drop_days: int = 10,
    drop_log: float = -0.10,
    rebound_days: int = 8,
    rebound_log: float = 0.05,
) -> tuple[list[str], list[Bar], int, int]:
    """Synthetic SPX: ~1% daily ATR baseline, peak at `th_idx`, trough at `tl_idx`, rebound."""
    total = warmup + drop_days + rebound_days
    dates = _trading_dates(total)
    closes = [5000.0]
    for i in range(1, warmup):
        # Gentle drift up; force final warmup bar to be the strict peak `T_H`.
        step = 0.0015 if (i % 2 == 0 or i == warmup - 1) else -0.0005
        closes.append(closes[-1] * (1.0 + step))
    th_idx = warmup - 1
    peak = closes[th_idx]
    for k in range(1, drop_days + 1):
        closes.append(peak * math.exp(drop_log * (k / drop_days)))
    tl_idx = th_idx + drop_days
    trough = closes[tl_idx]
    for k in range(1, rebound_days + 1):
        closes.append(trough * math.exp(rebound_log * (k / rebound_days)))
    bars = _bars_with_hl_spread(dates, closes, spread_pct=0.005)
    return dates, bars, th_idx, tl_idx


def _beta_stock_bars(
    dates: list[str],
    spx_bars: list[Bar],
    th_idx: int,
    *,
    beta: float,
    alpha_rebound: float = 0.0,
    tl_idx: int | None = None,
    spread_pct: float = 0.005,
) -> list[Bar]:
    """Generate a single-factor stock whose log return from `T_H` is `beta * ln(SPX/SPX_TH)`."""
    spx_closes = [b.close for b in spx_bars]
    spx_th = spx_closes[th_idx]
    closes: list[float] = []
    for i, sc in enumerate(spx_closes):
        if i <= th_idx:
            # Stable pre-peak history so frozen ATR20(T_H) is positive & clean
            base = 100.0 * math.exp(beta * math.log(sc / spx_closes[0]))
            closes.append(base)
        else:
            anchor = closes[th_idx]
            r_m = math.log(sc / spx_th)
            extra = 0.0
            if tl_idx is not None and i > tl_idx:
                frac = (i - tl_idx) / max(1, len(spx_closes) - 1 - tl_idx)
                extra = alpha_rebound * frac
            closes.append(anchor * math.exp(beta * r_m + extra))
    return _bars_with_hl_spread(dates, closes, spread_pct=spread_pct)


# --- 1. Market Pullback Window state machine ------------------------------------------------


def test_pullback_window_inactive_drawdown_tiny_bounce_and_rebound():
    # Mild -0.8% dip (< 2 * ~1% ATR) stays inactive.
    dates_flat, spx_flat, _, _ = _build_spx_pullback_scenario(drop_log=-0.008, rebound_days=0)
    win_none = res.detect_pullback_window(spx_flat)
    assert win_none.active is False
    assert win_none.phase == "none"

    # Deep -10% drop at trough -> active drawdown.
    dates, spx, th_idx, tl_idx = _build_spx_pullback_scenario(
        drop_log=-0.10, rebound_days=8, rebound_log=0.05
    )
    win_trough = res.detect_pullback_window(spx, as_of=dates[tl_idx])
    assert win_trough.active is True
    assert win_trough.phase == "drawdown"
    assert win_trough.t_high == dates[th_idx]
    assert win_trough.t_low == dates[tl_idx]

    # Tiny +0.05% uptick on T_L + 1 (< 1.0 * ATR%_SPX) MUST stay `drawdown` with `rr = None`!
    spx_tiny = list(spx[: tl_idx + 1])
    trough_c = spx_tiny[-1].close
    next_c = trough_c * 1.0005
    spx_tiny.append(Bar(dates[tl_idx + 1], next_c, next_c * 1.002, next_c * 0.998, next_c, 1e6))
    win_tiny = res.detect_pullback_window(spx_tiny)
    assert win_tiny.active is True
    assert win_tiny.phase == "drawdown"

    # Meaningful +5% rebound (>= 1.0 * ATR%_SPX) transitions cleanly to `rebound`.
    win_rebound = res.detect_pullback_window(spx)
    assert win_rebound.active is True
    assert win_rebound.phase == "rebound"
    assert win_rebound.t_high == dates[th_idx]
    assert win_rebound.t_low == dates[tl_idx]


def test_pullback_window_freezes_active_episode_past_63_sessions_and_expires_at_126():
    # Simulate a 2025-style multi-month crash & slow recovery lasting 130 sessions after T_H.
    dates, spx, th_idx, tl_idx = _build_spx_pullback_scenario(
        warmup=80, drop_days=30, drop_log=-0.18, rebound_days=105, rebound_log=0.14
    )
    # At T_H + 80 (> 63 sessions, still below SPX[T_H]): T_H MUST stay frozen on original peak!
    win_day80 = res.detect_pullback_window(spx, as_of=dates[th_idx + 80])
    assert win_day80.active is True
    assert win_day80.t_high == dates[th_idx]
    assert win_day80.t_low == dates[tl_idx]
    assert win_day80.phase == "rebound"

    # At T_H + 126: episode expires cleanly (unless a fresh pullback occurred in last 63d).
    win_day126 = res.detect_pullback_window(spx, as_of=dates[th_idx + 126])
    assert win_day126.active is False


# --- 2. Beta-invariance exact proof (β=2.0 & β=0.5 -> RR == 1.00) ---------------------------


def test_rr_is_exact_one_for_beta_2_and_beta_05_zero_alpha_stocks():
    dates, spx, th_idx, tl_idx = _build_spx_pullback_scenario(
        warmup=80, drop_days=10, drop_log=-0.10, rebound_days=8, rebound_log=0.05
    )
    win = res.detect_pullback_window(spx)
    assert win.phase == "rebound"

    beta2_bars = _beta_stock_bars(dates, spx, th_idx, beta=2.0, spread_pct=0.008)
    beta05_bars = _beta_stock_bars(dates, spx, th_idx, beta=0.5, spread_pct=0.003)
    alpha_bars = _beta_stock_bars(
        dates, spx, th_idx, beta=1.0, alpha_rebound=0.08, tl_idx=tl_idx, spread_pct=0.005
    )

    r_b2 = res.evaluate_constituent_resilience("STOCK_BETA2_NOALPHA", beta2_bars, win)
    r_b05 = res.evaluate_constituent_resilience("STOCK_DEF_LOWBETA", beta05_bars, win)
    r_alpha = res.evaluate_constituent_resilience("STOCK_TRUE_LEADER", alpha_bars, win)

    assert r_b2.resilience_status == "normal"
    assert r_b05.resilience_status == "normal"
    assert r_b2.rr == pytest.approx(1.0, abs=1e-4)
    assert r_b05.rr == pytest.approx(1.0, abs=1e-4)
    assert r_alpha.rr is not None and r_alpha.rr > 2.0

    ordered = sorted([r_b2, r_b05, r_alpha], key=res.resilience_sort_key)
    assert ordered[0].symbol == "STOCK_TRUE_LEADER"


# --- 3. Held+ / Held / broke_after_trough / mid-window V-crash guards -----------------------


def test_held_plus_held_post_trough_breakdown_and_path_mdd():
    dates, spx, th_idx, tl_idx = _build_spx_pullback_scenario(
        warmup=80, drop_days=10, drop_log=-0.10, rebound_days=8, rebound_log=0.05
    )
    win = res.detect_pullback_window(spx)
    n = len(dates)

    # A: Held+ (rose +3% during selloff, rose further to +8% on rebound)
    c_hp = [100.0] * (th_idx + 1)
    for k in range(1, tl_idx - th_idx + 1):
        c_hp.append(100.0 * (1.0 + 0.03 * k / (tl_idx - th_idx)))
    for k in range(1, n - tl_idx):
        c_hp.append(103.0 * (1.0 + 0.05 * k / (n - 1 - tl_idx)))
    r_hp = res.evaluate_constituent_resilience(
        "STOCK_HELD_PLUS", _bars_with_hl_spread(dates, c_hp, spread_pct=0.01), win
    )
    assert r_hp.resilience_status == "held_plus"
    assert r_hp.rr is None

    # B: Held (dipped -0.5% < 1 ATR ~2%, stays flat at -0.2%)
    c_h = [100.0] * (th_idx + 1) + [99.5] * (tl_idx - th_idx) + [99.8] * (n - 1 - tl_idx)
    r_h = res.evaluate_constituent_resilience(
        "STOCK_HELD", _bars_with_hl_spread(dates, c_h, spread_pct=0.01), win
    )
    assert r_h.resilience_status == "held"
    assert r_h.rr is None

    # C: Post-trough collapse! Held up (+2%) at T_L, then crashed -20% during SPX rebound!
    c_broke = [100.0] * (th_idx + 1) + [102.0] * (tl_idx - th_idx) + [80.0] * (n - 1 - tl_idx)
    r_broke = res.evaluate_constituent_resilience(
        "STOCK_POST_TROUGH_CRASH", _bars_with_hl_spread(dates, c_broke, spread_pct=0.01), win
    )
    assert r_broke.resilience_status == "broke_after_trough"
    assert r_broke.rr is None

    # D: Mid-window V-crash (crashed -15% midway through [T_H, T_L], recovered to -0.3% at T_L)
    # Path MDD <= -2 ATR disqualifies `held`; small |D_i| < 1 ATR keeps `rr = None` fail-closed.
    c_vcrash = [100.0] * (th_idx + 1) + [100.0] * (tl_idx - th_idx) + [102.0] * (n - 1 - tl_idx)
    c_vcrash[th_idx + 5] = 85.0
    c_vcrash[tl_idx] = 99.7
    r_vcrash = res.evaluate_constituent_resilience(
        "STOCK_MID_CRASH", _bars_with_hl_spread(dates, c_vcrash, spread_pct=0.01), win
    )
    assert r_vcrash.resilience_status == "normal"
    assert r_vcrash.rr is None

    # Verify rebound ranking: Held+ -> Held -> normal(rr) -> normal(no rr) -> broke_after_trough
    r_norm = res.evaluate_constituent_resilience(
        "STOCK_NORM", _beta_stock_bars(dates, spx, th_idx, beta=1.0), win
    )
    ordered = sorted([r_broke, r_vcrash, r_norm, r_h, r_hp], key=res.resilience_sort_key)
    assert [x.symbol for x in ordered] == [
        "STOCK_HELD_PLUS",
        "STOCK_HELD",
        "STOCK_NORM",
        "STOCK_MID_CRASH",
        "STOCK_POST_TROUGH_CRASH",
    ]


# --- 4. Reclaim states, event gap flags & truncation/depth invariance -----------------------


def test_reclaim_states_event_gap_and_invariance():
    dates, spx, th_idx, tl_idx = _build_spx_pullback_scenario(
        warmup=80, drop_days=10, drop_log=-0.10, rebound_days=8, rebound_log=0.05
    )
    win = res.detect_pullback_window(spx)

    # Stock dips below EMA20 & SMA50 during drawdown, then reclaims both during rebound.
    reclaim_bars = _beta_stock_bars(
        dates, spx, th_idx, beta=1.0, alpha_rebound=0.10, tl_idx=tl_idx, spread_pct=0.005
    )
    r_rec = res.evaluate_constituent_resilience("STOCK_RECLAIM", reclaim_bars, win)
    assert r_rec.ema20_state == "reclaimed"
    assert r_rec.reclaim_ema20_date is not None
    assert win.t_high is not None and win.as_of is not None
    assert win.t_high <= r_rec.reclaim_ema20_date <= win.as_of
    assert r_rec.s50 is not None and r_rec.s50 > 0.0

    # Earnings date inside [T_H, t] triggers event_gap_flag; future earnings after as_of does NOT.
    r_earn = res.evaluate_constituent_resilience(
        "STOCK_EARN", reclaim_bars, win, earnings_dates=(dates[tl_idx],)
    )
    assert r_earn.event_gap_flag is True
    assert "earnings_in_window" in r_earn.event_gap_reasons

    # Intraday close-to-prev-close +18% move (zero overnight gap) still triggers price_gap_15pct!
    gap_bars = list(reclaim_bars)
    prev_c = gap_bars[tl_idx].close
    jump_c = prev_c * 1.18
    gap_bars[tl_idx + 1] = Bar(dates[tl_idx + 1], prev_c, jump_c, prev_c, jump_c, 1e6)
    r_gap = res.evaluate_constituent_resilience("STOCK_GAP", gap_bars, win)
    assert r_gap.event_gap_flag is True
    assert "price_gap_15pct" in r_gap.event_gap_reasons

    # Strict as_of truncation invariance: appending future bars + future earnings changes nothing.
    cutoff = dates[-1]
    future_dates = _trading_dates(
        5, start=(date.fromisoformat(cutoff) + timedelta(days=3)).isoformat()
    )
    spx_ext = [*spx, *_bars_with_hl_spread(future_dates, [9999.0] * 5)]
    stock_ext = [*reclaim_bars, *_bars_with_hl_spread(future_dates, [999.0] * 5)]
    win_ext = res.detect_pullback_window(spx_ext, as_of=cutoff)
    assert win_ext == win
    r_ext = res.evaluate_constituent_resilience(
        "STOCK_RECLAIM",
        stock_ext,
        win_ext,
        earnings_dates=(future_dates[0],),
        as_of=cutoff,
    )
    assert r_ext == r_rec

    # History depth invariance: prepending 250 extra historical bars yields identical outputs.
    # (Bounded 201-bar ATR warmup & 200-bar EMA20 warmup.)
    long_dates = _trading_dates(300 + len(dates), start="2022-01-03")
    prefix_dates = long_dates[:300]
    aligned_dates = long_dates[300:]
    # Re-stamp dates cleanly on same price sequence
    spx_short = [
        Bar(d, b.open, b.high, b.low, b.close, b.volume)
        for d, b in zip(aligned_dates, spx, strict=True)
    ]
    stk_short = [
        Bar(d, b.open, b.high, b.low, b.close, b.volume)
        for d, b in zip(aligned_dates, reclaim_bars, strict=True)
    ]
    # Add 150 bars of flat history before `spx_short` (so th_idx >= 230 > ATR_WARMUP_BARS=201)
    pad_dates_a = prefix_dates[150:]
    pad_dates_b = prefix_dates
    spx_a = _bars_with_hl_spread(pad_dates_a, [spx_short[0].close] * len(pad_dates_a)) + spx_short
    spx_b = _bars_with_hl_spread(pad_dates_b, [spx_short[0].close] * len(pad_dates_b)) + spx_short
    stk_a = _bars_with_hl_spread(pad_dates_a, [stk_short[0].close] * len(pad_dates_a)) + stk_short
    stk_b = _bars_with_hl_spread(pad_dates_b, [stk_short[0].close] * len(pad_dates_b)) + stk_short

    wa = res.detect_pullback_window(spx_a)
    wb = res.detect_pullback_window(spx_b)
    assert wa == wb
    ra = res.evaluate_constituent_resilience("STOCK_DEPTH", stk_a, wa)
    rb = res.evaluate_constituent_resilience("STOCK_DEPTH", stk_b, wb)
    assert ra == rb


def test_never_broke_below_missing_open_inactive_and_missing_bar_fail_closed():
    dates, spx, th_idx, tl_idx = _build_spx_pullback_scenario(
        warmup=81, drop_days=10, drop_log=-0.10, rebound_days=8, rebound_log=0.05
    )
    win = res.detect_pullback_window(spx)

    # Stock steadily rising every day -> never broke EMA20 or SMA50 during [T_H, t].
    rising = [100.0 * math.exp(0.004 * i) for i in range(len(dates))]
    r_up = res.evaluate_constituent_resilience(
        "STOCK_NEVER_BROKE", _bars_with_hl_spread(dates, rising), win
    )
    assert r_up.ema20_state == "never_broke"
    assert r_up.reclaim_ema20_date is None
    assert r_up.sma50_state == "never_broke"
    assert r_up.reclaim_sma50_date is None

    # Stock still falling -> below EMA20 and SMA50.
    falling = [200.0 * math.exp(-0.005 * i) for i in range(len(dates))]
    r_dn = res.evaluate_constituent_resilience(
        "STOCK_BELOW", _bars_with_hl_spread(dates, falling), win
    )
    assert r_dn.ema20_state == "below"
    assert r_dn.sma50_state == "below"

    # Missing open (<= 0) sets open_missing_in_window=True and still catches close-to-close gap.
    bars_miss_open = _bars_with_hl_spread(dates, rising)
    prev_c = bars_miss_open[tl_idx].close
    jump_c = prev_c * 1.20
    bars_miss_open[tl_idx + 1] = Bar(dates[tl_idx + 1], 0.0, jump_c, prev_c, jump_c, 1e6)
    r_miss = res.evaluate_constituent_resilience("STOCK_MISS_OPEN", bars_miss_open, win)
    assert r_miss.open_missing_in_window is True
    assert r_miss.event_gap_flag is True

    # Missing bar on window.as_of -> fail-closed (never forward-filled).
    r_stale = res.evaluate_constituent_resilience(
        "STOCK_STALE", _bars_with_hl_spread(dates[:-1], rising[:-1]), win
    )
    assert r_stale.d_atr is None
    assert r_stale.rr is None

    # Inactive window -> status "inactive"
    inactive = res.PullbackWindow(
        version=res.RESILIENCE_VERSION,
        active=False,
        phase="none",
        as_of=dates[-1],
        t_high=None,
        t_low=None,
        spx_high=None,
        spx_low=None,
        spx_current=None,
        spx_atr20_pct_at_high=None,
        d_m=None,
        u_m=None,
        spx_drawdown_pct=None,
        spx_rebound_pct=None,
        sessions_since_high=None,
    )
    r_inact = res.evaluate_constituent_resilience(
        "STOCK_INACT", _bars_with_hl_spread(dates, rising), inactive
    )
    assert r_inact.resilience_status == "inactive"
    assert r_inact.phase == "none"


def test_non_latching_phase_reversion_post_trough_path_mdd_and_param_guards():
    # A1: Non-latching phase: rebound reverts cleanly to `drawdown` (rr=None) when SPX sags back
    # within < 1.0 * ATR%_SPX of T_L without making a new low (preventing tiny-U_m RR blow-up).
    dates, spx, th_idx, tl_idx = _build_spx_pullback_scenario(
        warmup=81, drop_days=10, drop_log=-0.10, rebound_days=8, rebound_log=0.05
    )
    win_mid = res.detect_pullback_window(spx)
    assert win_mid.phase == "rebound"
    # Append 2 sessions sagging back to +0.2% above T_L (still > T_L, but < 1.0 * ATR%_SPX ~1%)
    extra_dates = _trading_dates(
        3, start=(date.fromisoformat(dates[-1]) + timedelta(days=3)).isoformat()
    )
    tl_close = spx[tl_idx].close
    sag_c = tl_close * 1.002
    spx_sag = [
        *spx,
        Bar(extra_dates[0], sag_c, sag_c * 1.005, sag_c * 0.995, sag_c, 1e6),
    ]
    win_sag = res.detect_pullback_window(spx_sag)
    assert win_sag.active is True
    assert win_sag.t_high == dates[th_idx]
    assert win_sag.t_low == dates[tl_idx]
    assert win_sag.phase == "drawdown"

    # M3: Stock that held at T_L, then plunged -6% (-3 ATR) mid-rebound and recovered to -0.5% at t
    # MUST be demoted to `broke_after_trough` (not `held`).
    n = len(dates)
    c_post_v = [100.0] * (th_idx + 1) + [100.5] * (tl_idx - th_idx) + [99.5] * (n - 1 - tl_idx)
    c_post_v[tl_idx + 3] = 88.0  # > -2 ATR crash during [T_L, t]
    r_post_v = res.evaluate_constituent_resilience(
        "STOCK_POST_V", _bars_with_hl_spread(dates, c_post_v, spread_pct=0.01), win_mid
    )
    assert r_post_v.resilience_status == "broke_after_trough"
    assert r_post_v.rr is None

    # Hydrogen Nit 3: NaN / non-positive parameter guards raise ValueError fail-closed.
    with pytest.raises(ValueError):
        res.detect_pullback_window(spx, activation_atr_mult=float("nan"))
    with pytest.raises(ValueError):
        res.evaluate_constituent_resilience(
            "STOCK_BAD_PARAM", _bars_with_hl_spread(dates, c_post_v), win_mid, held_atr_mult=0.0
        )
