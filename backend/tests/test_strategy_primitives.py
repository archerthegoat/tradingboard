"""Adversarial anti-lookahead, scale-invariance, and formula tests for `strategy_primitives.py`."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta

import pytest

from app.domain import series_core as ev
from app.domain import strategy_primitives as prim
from app.domain import total_return as tr
from app.domain.bars import Bar


def _synthetic_bars(
    n: int,
    *,
    seed: int = 42,
    start_price: float = 100.0,
    drift: float = 0.0005,
    vol: float = 0.015,
) -> tuple[list[str], list[Bar]]:
    rng = random.Random(seed)
    dates: list[str] = []
    bars: list[Bar] = []
    cur_d = date(2024, 1, 2)
    px = start_price
    while len(bars) < n:
        if cur_d.weekday() < 5:
            r = drift + rng.gauss(0.0, vol)
            o = px * (1.0 + rng.gauss(0.0, vol * 0.3))
            c = max(1.0, px * math.exp(r))
            hi = max(o, c) * (1.0 + abs(rng.gauss(0.0, 0.006)) + 0.002)
            lo = max(0.5, min(o, c) * (1.0 - abs(rng.gauss(0.0, 0.006)) - 0.002))
            ds = cur_d.isoformat()
            dates.append(ds)
            bars.append(Bar(ds, o, hi, lo, c, 1_000_000.0))
            px = c
        else:
            pass
        cur_d += timedelta(days=1)
    return dates, bars


def _scale_bars(bars: list[Bar], factor: float) -> list[Bar]:
    return [
        Bar(b.date, b.open * factor, b.high * factor, b.low * factor, b.close * factor, b.volume)
        for b in bars
    ]


def test_build_signal_close_series_no_silent_fallback_and_causal_tr():
    dates, bars = _synthetic_bars(20, seed=7)
    divs = {dates[10]: 2.0}
    cov_full = tr.DividendCoverageWindow(dates[0], dates[-1])
    cov_short = tr.DividendCoverageWindow(dates[2], dates[-1])

    # Missing coverage under total_return MUST fail closed (no silent fallback to raw close).
    with pytest.raises(ValueError, match="total_return_coverage_missing"):
        prim.build_signal_close_series(
            bars, divs, None, return_basis="total_return", symbol="ETF_X"
        )
    with pytest.raises(ValueError, match="total_return_coverage_missing"):
        prim.build_signal_close_series(
            bars, divs, cov_short, return_basis="total_return", symbol="ETF_X"
        )

    # Unmatched dividend ex_date inside (anchor, end] MUST fail closed.
    with pytest.raises(ValueError, match="unmatched_dividend_ex_date"):
        prim.build_signal_close_series(
            bars, {"2024-01-06": 1.0}, cov_full, return_basis="total_return", symbol="ETF_X"
        )

    tr_closes = prim.build_signal_close_series(
        bars, divs, cov_full, return_basis="total_return", symbol="ETF_X"
    )
    pr_closes = prim.build_signal_close_series(
        bars, divs, None, return_basis="price_return_only", symbol="ETF_X"
    )
    assert tr_closes[0] == 1.0
    assert pr_closes[0] == bars[0].close
    # Inserting a future dividend at index 15 must NOT alter TR closes at 0..14 (zero lookahead).
    tr_future_div = prim.build_signal_close_series(
        bars, {dates[10]: 2.0, dates[15]: 15.0}, cov_full, return_basis="total_return"
    )
    assert tr_closes[:15] == tr_future_div[:15]
    assert tr_future_div[15] > tr_closes[15]


def test_exact_primitive_formulas_and_events_drawdown_parity():
    # 1. close_above_sma: tie evaluates False
    assert prim.eval_close_above_sma([10.0, 10.0, 10.0, 12.0], 3) == (None, None, False, True)

    # 2. ema_cross: alpha = 2/(n+1), SMA seed at n-1
    px_up = [100.0 + i for i in range(10)]
    ema_res = prim.eval_ema_cross(px_up, fast=2, slow=4)
    assert ema_res[:3] == (None, None, None)
    assert all(v is True for v in ema_res[3:])

    # 3. tsmom with skip_days
    px_ts = [100.0, 105.0, 110.0, 108.0, 102.0]
    assert prim.eval_tsmom(px_ts, lookback=3, skip_days=1) == (None, None, None, True, True)
    assert prim.eval_tsmom(px_ts, lookback=3, skip_days=0) == (None, None, None, True, False)

    # 4. donchian_breakout: close-only stateful latch on strictly prior windows
    px_dc = [10.0, 12.0, 11.0, 13.0, 11.5, 11.2, 9.0, 10.0]
    # entry_n=3, exit_n=2:
    # idx 3: 13 > max(10,12,11)=12 -> True
    # idx 4: 11.5 not > max(12,11,13)=13, not < min(11,13)=11 -> hold True
    # idx 5: 11.2 not < min(13,11.5)=11.5 -> False!
    # idx 6: 9.0 < min(11.5,11.2) -> False
    # idx 7: 10.0 neither -> hold False
    assert prim.eval_donchian_breakout(px_dc, entry_n=3, exit_n=2) == (
        None,
        None,
        None,
        True,
        True,
        False,
        False,
        False,
    )

    # 5. drawdown_from_high parity with events._precompute_rolling_drawdowns
    _, bars = _synthetic_bars(40, seed=11)
    closes = [b.close for b in bars]
    dd_prim = prim.eval_drawdown_from_high(closes, 10)
    dd_ev = tuple(ev._precompute_rolling_drawdowns(closes, 10))
    assert dd_prim == dd_ev
    assert all(v is None or v <= 0.0 for v in dd_prim)

    # 6. atr ex-dividend adjustment & flat bar rejection
    ex_bars = [
        Bar("2026-01-02", 100.0, 101.0, 99.0, 100.0, 1e6),
        Bar("2026-01-05", 100.0, 101.0, 99.0, 100.0, 1e6),  # TR = 2.0
        Bar("2026-01-06", 95.0, 96.0, 94.0, 95.0, 1e6),  # Ex-div $5 -> adj_prev=95, TR = 2.0!
    ]
    atr_ex = prim.eval_atr(ex_bars, {"2026-01-06": 5.0}, window=2)
    assert atr_ex[0] is None and atr_ex[1] is None
    assert abs((atr_ex[2] or 0.0) - 2.0) < 1e-12

    flat_bars = [
        Bar("2026-01-02", 100.0, 101.0, 99.0, 100.0, 1e6),
        Bar("2026-01-05", 100.0, 100.0, 100.0, 100.0, 1e6),  # Flat bar!
        Bar("2026-01-06", 100.0, 101.0, 99.0, 100.0, 1e6),
    ]
    assert prim.eval_atr(flat_bars, {}, window=2) == (None, None, None)

    # 7. rel_strength symmetric log-ratio
    rs = prim.eval_rel_strength([100.0, 110.0, 121.0], [100.0, 100.0, 110.0], window=2)
    assert rs[0] is None and rs[1] is None
    assert abs((rs[2] or 0.0) - (math.log(1.21) - math.log(1.10))) < 1e-12

    # 8. event_ref hold extension, same-day exit wins, unknown contaminates hold_days window
    d_ev = [
        "2026-01-02",
        "2026-01-05",
        "2026-01-06",
        "2026-01-07",
        "2026-01-08",
        "2026-01-09",
        "2026-01-12",
        "2026-01-13",
    ]
    entries = {
        "2026-01-02": "not_triggered",
        "2026-01-05": "triggered",
        "2026-01-06": "not_triggered",
        "2026-01-07": "triggered",  # Same day as exit -> exit wins!
        "2026-01-08": "insufficient_data",  # Unknown contaminates idx 4, 5, 6 (hold_days=3)!
        "2026-01-09": "not_triggered",
        "2026-01-12": "not_triggered",
        "2026-01-13": "not_triggered",
    }
    exits = {
        "2026-01-02": "not_triggered",
        "2026-01-05": "not_triggered",
        "2026-01-06": "not_triggered",
        "2026-01-07": "triggered",
        "2026-01-08": "not_triggered",
        "2026-01-09": "not_triggered",
        "2026-01-12": "not_triggered",
        "2026-01-13": "not_triggered",
    }
    assert prim.eval_event_ref(d_ev, entries, hold_days=3, exit_statuses=exits) == (
        False,
        True,
        True,
        False,
        None,
        None,
        None,
        False,
    )

    # Unknown exit while active MUST clear active window and contaminate [idx .. idx+hold_days-1]
    entries_u = {d: ("triggered" if i == 1 else "not_triggered") for i, d in enumerate(d_ev)}
    exits_u = {d: ("insufficient_data" if i == 2 else "not_triggered") for i, d in enumerate(d_ev)}
    assert prim.eval_event_ref(d_ev, entries_u, hold_days=3, exit_statuses=exits_u) == (
        False,
        True,
        None,
        None,
        None,
        False,
        False,
        False,
    )


def test_all_9_primitives_future_tampering_negative_and_day_t_positive_controls():
    """For EVERY one of the 9 closed primitives:
    1) Tampering future data (> t) via 10x scaling, random perturbation, single bar t+1,
       future dividends, and future event triggers MUST leave outputs[0..t] byte-identical.
    2) Positive control: tampering bar/event at day `t` MUST alter output at `t` (proves
       no primitive is stuck at a constant).
    3) Scale invariance (I-2a): scaling all bars & dividends by c > 0 yields byte-identical
       boolean outputs and c-scaled ATR.
    """
    n = 90
    t_cut = 60
    dates, bars_base = _synthetic_bars(n, seed=101, start_price=100.0, vol=0.02)
    _, bench_base = _synthetic_bars(n, seed=202, start_price=200.0, vol=0.015)
    divs_base = {dates[20]: 1.5, dates[50]: 1.6}
    bench_divs_base = {dates[30]: 2.0}
    cov = tr.DividendCoverageWindow(dates[0], dates[-1])

    ev_entry_base = {
        d: ("triggered" if i in {25, 58} else "not_triggered") for i, d in enumerate(dates)
    }
    ev_exit_base = {d: ("triggered" if i in {35} else "not_triggered") for i, d in enumerate(dates)}

    # Build 4 future-tampered datasets (> t_cut): 10x, random, single bar t+1, future dividend+event
    rng = random.Random(999)

    def _tamper_10x(bs: list[Bar]) -> list[Bar]:
        return [
            b
            if i <= t_cut
            else Bar(b.date, b.open * 10, b.high * 10, b.low * 10, b.close * 10, b.volume)
            for i, b in enumerate(bs)
        ]

    def _tamper_rand(bs: list[Bar]) -> list[Bar]:
        out: list[Bar] = []
        for i, b in enumerate(bs):
            if i <= t_cut:
                out.append(b)
            else:
                f = rng.uniform(0.2, 5.0)
                out.append(Bar(b.date, b.open * f, b.high * f, b.low * f, b.close * f, b.volume))
        return out

    def _tamper_t_plus_1(bs: list[Bar]) -> list[Bar]:
        out = list(bs)
        b = out[t_cut + 1]
        out[t_cut + 1] = Bar(
            b.date, b.open * 7.0, b.high * 8.0, b.low * 6.0, b.close * 7.5, b.volume
        )
        return out

    tampered_variants = [
        (
            _tamper_10x(bars_base),
            _tamper_10x(bench_base),
            dict(divs_base),
            dict(bench_divs_base),
            dict(ev_entry_base),
            dict(ev_exit_base),
        ),
        (
            _tamper_rand(bars_base),
            _tamper_rand(bench_base),
            dict(divs_base),
            dict(bench_divs_base),
            dict(ev_entry_base),
            dict(ev_exit_base),
        ),
        (
            _tamper_t_plus_1(bars_base),
            _tamper_t_plus_1(bench_base),
            dict(divs_base),
            dict(bench_divs_base),
            dict(ev_entry_base),
            dict(ev_exit_base),
        ),
        (
            list(bars_base),
            list(bench_base),
            {**divs_base, dates[t_cut + 1]: 25.0},
            {**bench_divs_base, dates[t_cut + 2]: 30.0},
            {**ev_entry_base, dates[t_cut + 1]: "triggered"},
            {**ev_exit_base, dates[t_cut + 1]: "triggered"},
        ),
    ]

    def _run_all_9(
        bs: list[Bar],
        bbs: list[Bar],
        ds: dict[str, float],
        bds: dict[str, float],
        en_ev: dict[str, str],
        ex_ev: dict[str, str],
    ) -> dict[str, tuple]:
        tr_p = prim.build_signal_close_series(bs, ds, cov, return_basis="total_return")
        tr_b = prim.build_signal_close_series(bbs, bds, cov, return_basis="total_return")
        return {
            "close_above_sma": prim.eval_close_above_sma(tr_p, 10),
            "ema_cross": prim.eval_ema_cross(tr_p, 5, 15),
            "tsmom": prim.eval_tsmom(tr_p, 15, skip_days=2),
            "donchian_breakout": prim.eval_donchian_breakout(tr_p, 12, 6),
            "realized_vol_fixed": prim.eval_realized_vol_signal(
                tr_p, 10, op="gt", threshold_pct=25
            ),
            "realized_vol_pct": prim.eval_realized_vol_signal(
                tr_p, 10, op="gt", pct_lookback=25, pct_threshold=0.50
            ),
            "atr_pct": prim.eval_atr_pct_signal(bs, ds, 10, op="gt", threshold_pct=3),
            "drawdown_from_high": prim.eval_drawdown_signal(tr_p, 15, op="le", threshold_pct=-5),
            "rel_strength": prim.eval_rel_strength_signal(tr_p, tr_b, 12),
            "event_ref": prim.eval_event_ref(dates, en_ev, 5, exit_statuses=ex_ev),
        }

    base_out = _run_all_9(
        bars_base, bench_base, divs_base, bench_divs_base, ev_entry_base, ev_exit_base
    )

    # 1) Negative anti-lookahead assertions across all 4 future-tampering attacks
    for variant in tampered_variants:
        tamp_out = _run_all_9(*variant)
        for name in base_out:
            assert base_out[name][: t_cut + 1] == tamp_out[name][: t_cut + 1], (
                f"Lookahead leaked into {name} at <= {t_cut}"
            )

    # 2) Positive controls: tampering bar/event at day `t_cut` MUST flip each primitive at `t_cut`
    # (for tsmom with skip_days=2, tamper t_cut - 2 so the active observation moves).
    def _with_bar_t(idx: int, mult: float) -> list[Bar]:
        out = list(bars_base)
        b = out[idx]
        out[idx] = Bar(b.date, b.open * mult, b.high * mult, b.low * mult, b.close * mult, b.volume)
        return out

    # Extreme spike up vs crash down at t_cut flips directional/vol/dd/RS primitives at t_cut
    up_out = _run_all_9(
        _with_bar_t(t_cut, 5.0), bench_base, divs_base, bench_divs_base, ev_entry_base, ev_exit_base
    )
    dn_out = _run_all_9(
        _with_bar_t(t_cut, 0.2), bench_base, divs_base, bench_divs_base, ev_entry_base, ev_exit_base
    )
    for name in (
        "close_above_sma",
        "ema_cross",
        "donchian_breakout",
        "drawdown_from_high",
        "rel_strength",
    ):
        assert up_out[name][t_cut] != dn_out[name][t_cut], f"Positive control failed for {name}"

    # tsmom(lookback=15, skip_days=2) responds to bar at t_cut - 2
    ts_up = _run_all_9(
        _with_bar_t(t_cut - 2, 5.0),
        bench_base,
        divs_base,
        bench_divs_base,
        ev_entry_base,
        ev_exit_base,
    )
    ts_dn = _run_all_9(
        _with_bar_t(t_cut - 2, 0.2),
        bench_base,
        divs_base,
        bench_divs_base,
        ev_entry_base,
        ev_exit_base,
    )
    assert ts_up["tsmom"][t_cut] is True and ts_dn["tsmom"][t_cut] is False

    # realized_vol (fixed & rolling pct) and atr_pct respond to extreme bar range/move at t_cut
    assert up_out["realized_vol_fixed"][t_cut] is True
    assert up_out["realized_vol_pct"][t_cut] is True
    wide_bars = list(bars_base)
    wb = wide_bars[t_cut]
    wide_bars[t_cut] = Bar(wb.date, wb.open, wb.close * 3.0, wb.close * 0.2, wb.close, wb.volume)
    wide_atr = prim.eval_atr_pct_signal(wide_bars, divs_base, 10, op="gt", threshold_pct=3)
    assert wide_atr[t_cut] is True

    # event_ref responds to exit trigger at t_cut
    ex_flip = {**ev_exit_base, dates[t_cut]: "triggered"}
    assert base_out["event_ref"][t_cut] is True
    assert prim.eval_event_ref(dates, ev_entry_base, 5, exit_statuses=ex_flip)[t_cut] is False

    # 3) Scale invariance (I-2a): multiplying all bars & dividends by c = 3.7
    scale = 3.7
    scaled_divs = {k: v * scale for k, v in divs_base.items()}
    scaled_bdivs = {k: v * scale for k, v in bench_divs_base.items()}
    scaled_out = _run_all_9(
        _scale_bars(bars_base, scale),
        _scale_bars(bench_base, scale),
        scaled_divs,
        scaled_bdivs,
        ev_entry_base,
        ev_exit_base,
    )
    for name in base_out:
        assert base_out[name] == scaled_out[name], f"Scale invariance failed for {name}"

    atr_raw = prim.eval_atr(bars_base, divs_base, 10)
    atr_scaled = prim.eval_atr(_scale_bars(bars_base, scale), scaled_divs, 10)
    for v1, v2 in zip(atr_raw, atr_scaled, strict=True):
        if v1 is None:
            assert v2 is None
        else:
            assert v2 is not None and abs(v2 - v1 * scale) < 1e-9
