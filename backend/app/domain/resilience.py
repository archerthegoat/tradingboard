"""Pure-domain beta-invariant market pullback resilience & rebound metrics (`resilience-v1`).

Replaces naive down-day relative strength (which mechanically favors low-beta defensive stocks)
and raw bounce-from-low percentage (which mechanically rewards high-beta crash-and-bounce noise)
with a single market-wide SPX pullback window and 3 transparent descriptive metrics:

1. **Market Pullback Window (`detect_pullback_window`)**:
   - Strictly causal state machine over SPX daily bars `<= as_of`:
     - When inactive, inspects trailing `63` sessions for `T_H` (latest argmax close) and `T_L`
       (latest argmin close for `d >= T_H`); activates iff `D_m = ln(SPX[T_L] / SPX[T_H]) <= -2.0 *
       ATR%_SPX(T_H)` where `ATR%_SPX(T_H) = Wilder_ATR20(T_H) / SPX[T_H]` (decimal).
     - Once active, freezes `T_H` until either `SPX[t] >= SPX[T_H]` (full recovery) OR `126`
       sessions have elapsed since `T_H` (prevents 63-day rolling peak drift during multi-month
       drawdowns such as 2025-02 -> 2025-05).
     - `phase == "rebound"` holds whenever `t > T_L` AND `U_m = ln(SPX[t] / SPX[T_L]) >= 1.0 *
       ATR%_SPX(T_H)` (non-latching: if SPX sags back within `< 1.0 * ATR%` of `T_L` or makes a
       new low, `phase` reverts cleanly to `"drawdown"` with `rr = None` so tiny `U_m` never blows
       up the `RR` denominator).
2. **Constituent Metrics (`evaluate_constituent_resilience`)**:
   - `M1` Drawdown depth in own frozen ATR units: `d_atr = ln(C_i[t] / C_i[T_H]) / ATR%_i(T_H)`.
   - `M2` Structural standing: `s50 = (C_i[t] - SMA50_i[t]) / ATR20_i(T_H)` plus explicit MA states
     `ema20_state / sma50_state in {"never_broke", "reclaimed", "below"}` and reclaim dates.
   - `M3` Beta-invariant relative recovery rate (computed strictly for `normal` constituents with
     `D_i <= -1.0 * ATR%_i(T_H)` during `phase == "rebound"`):
     `rr = (U_i / |D_i|) / (U_m / |D_m|)`. Under a pure zero-alpha single-factor model
     (`D_i = beta * D_m`, `U_i = beta * U_m`), `beta` cancels exactly (`rr == 1.00`).
3. **Fail-Closed Status & Path Guards**:
   - `held_plus`: `D_i >= 0`, current `d_atr >= 0`, and full-window `[T_H, t]` path drawdown
     `mdd_atr > -2.0` (`rr = None`).
   - `held`: `D_i > -1.0 * ATR%_i(T_H)`, current `d_atr > -1.0`, and full-window `[T_H, t]` path
     drawdown `mdd_atr > -2.0` (`rr = None`).
   - `broke_after_trough`: passed `held` at `T_L` (both `D_i > -1 ATR` and `[T_H, T_L]` drawdown
     `> -2.0 ATR`), but broke down during `[T_L, t]` (`d_atr <= -1.0` or post-trough path trough
     `<= -2.0 ATR`), demoted below `held` with `rr = None`.
   - `event_gap_flag`: earnings date in `[T_H, t]` or single-day jump
     `max(|O_d / C_{d-1} - 1|, |C_d / C_{d-1} - 1|) >= 15%`.

Strictly pure Python: zero I/O, zero pandas/numpy, zero look-ahead.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.domain.bars import Bar, ema

RESILIENCE_VERSION = "resilience-v1"

LOOKBACK_SESSIONS = 63
MAX_EPISODE_SESSIONS = 126
STATE_SCAN_SESSIONS = MAX_EPISODE_SESSIONS * 3
ATR_PERIOD = 20
# 10x Wilder period + 1 initial close -> 200 TRs; seed weight decays to (19/20)^180 ~= 9.8e-5.
ATR_WARMUP_BARS = 201
EMA20_PERIOD = 20
EMA20_WARMUP_BARS = 200
SMA50_PERIOD = 50

MARKET_ACTIVATION_ATR_MULT = 2.0
MARKET_REBOUND_ATR_MULT = 1.0
HELD_ATR_MULT = 1.0
HELD_PATH_MDD_ATR_MULT = 2.0
EVENT_GAP_THRESHOLD = 0.15

PullbackPhase = Literal["none", "drawdown", "rebound"]
ResilienceStatus = Literal["held_plus", "held", "broke_after_trough", "normal", "inactive"]
MaReclaimState = Literal["never_broke", "reclaimed", "below"]


@dataclass(frozen=True, slots=True)
class PullbackWindow:
    version: str
    active: bool
    phase: PullbackPhase
    as_of: str | None
    t_high: str | None
    t_low: str | None
    spx_high: float | None
    spx_low: float | None
    spx_current: float | None
    spx_atr20_pct_at_high: float | None
    d_m: float | None
    u_m: float | None
    spx_drawdown_pct: float | None
    spx_rebound_pct: float | None
    sessions_since_high: int | None


@dataclass(frozen=True, slots=True)
class ConstituentResilience:
    symbol: str
    as_of: str | None
    phase: PullbackPhase
    resilience_status: ResilienceStatus
    d_i: float | None
    u_i: float | None
    mdd_atr: float | None
    atr20_at_high: float | None
    atr20_pct_at_high: float | None
    d_atr: float | None
    s50: float | None
    rr: float | None
    ema20_state: MaReclaimState | None
    reclaim_ema20_date: str | None
    sma50_state: MaReclaimState | None
    reclaim_sma50_date: str | None
    event_gap_flag: bool
    event_gap_reasons: tuple[str, ...]
    open_missing_in_window: bool
    version: str = RESILIENCE_VERSION


def _finite_pos(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    else:
        pass
    val = float(raw)
    if math.isfinite(val) and val > 0.0:
        return val
    else:
        return None


def _slice_bars_le(bars: Sequence[Bar], as_of: str | None) -> list[Bar]:
    """Chronologically sort, deduplicate by date (keeping last entry), and truncate `<= as_of`."""
    if not bars:
        return []
    else:
        pass
    by_day: dict[str, Bar] = {}
    for bar in sorted(bars, key=lambda b: b.date):
        by_day[bar.date[:10]] = bar
    ordered = [by_day[d] for d in sorted(by_day)]
    if as_of is None:
        return ordered
    else:
        pass
    cutoff = as_of[:10]
    dates = [b.date[:10] for b in ordered]
    pos = bisect_right(dates, cutoff)
    return ordered[:pos]


def wilder_atr20(
    bars: Sequence[Bar],
    *,
    period: int = ATR_PERIOD,
    warmup_bars: int = ATR_WARMUP_BARS,
) -> tuple[float, float] | None:
    """Bounded-warmup Wilder ATR returning `(atr_abs, atr_pct_decimal)` at `bars[-1]`.

    Fail-closed (`None`) if fewer than `period + 1` bars exist, any OHLC value in the warmup
    window is invalid (`<= 0`, non-finite, `high < low`), or the resulting ATR is `<= 0`.
    """
    if period < 1:
        raise ValueError("period must be >= 1")
    else:
        pass
    if warmup_bars < period + 1:
        raise ValueError("warmup_bars must be >= period + 1")
    else:
        pass
    if len(bars) < period + 1:
        return None
    else:
        pass

    seg = bars[-warmup_bars:]
    for bar in seg:
        if (
            _finite_pos(bar.high) is None
            or _finite_pos(bar.low) is None
            or _finite_pos(bar.close) is None
            or bar.high < bar.low
        ):
            return None
        else:
            pass

    trs: list[float] = []
    for i in range(1, len(seg)):
        prev_c = seg[i - 1].close
        cur = seg[i]
        tr = max(cur.high - cur.low, abs(cur.high - prev_c), abs(cur.low - prev_c))
        if not math.isfinite(tr) or tr < 0.0:
            return None
        else:
            trs.append(tr)

    atr = math.fsum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    last_close = seg[-1].close
    atr_pct = atr / last_close
    if not math.isfinite(atr) or not math.isfinite(atr_pct) or atr <= 0.0 or atr_pct <= 0.0:
        return None
    else:
        return atr, atr_pct


def _inactive_window(as_of: str | None) -> PullbackWindow:
    return PullbackWindow(
        version=RESILIENCE_VERSION,
        active=False,
        phase="none",
        as_of=as_of,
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


def detect_pullback_window(
    spx_bars: Sequence[Bar],
    *,
    as_of: str | None = None,
    lookback_sessions: int = LOOKBACK_SESSIONS,
    max_episode_sessions: int = MAX_EPISODE_SESSIONS,
    activation_atr_mult: float = MARKET_ACTIVATION_ATR_MULT,
    rebound_atr_mult: float = MARKET_REBOUND_ATR_MULT,
) -> PullbackWindow:
    """Detect the active market-wide SPX pullback window causally as of `as_of`."""
    if lookback_sessions < 2 or max_episode_sessions < lookback_sessions:
        raise ValueError("lookback_sessions must be >= 2 and <= max_episode_sessions")
    else:
        pass
    if _finite_pos(activation_atr_mult) is None or _finite_pos(rebound_atr_mult) is None:
        raise ValueError("ATR multipliers must be positive and finite")
    else:
        pass

    bars = _slice_bars_le(spx_bars, as_of)
    if len(bars) < ATR_PERIOD + 2:
        return _inactive_window(bars[-1].date[:10] if bars else None)
    else:
        pass

    n = len(bars)
    resolved_as_of = bars[-1].date[:10]
    closes = [b.close for b in bars]
    atr_cache: dict[int, float | None] = {}

    def _atr_pct_at(idx: int) -> float | None:
        if idx in atr_cache:
            return atr_cache[idx]
        else:
            res = wilder_atr20(bars[: idx + 1])
            val = res[1] if res is not None else None
            atr_cache[idx] = val
            return val

    scan_start = max(0, n - max(STATE_SCAN_SESSIONS, max_episode_sessions * 3))
    active_th_idx: int | None = None
    active_atrp: float | None = None

    for i in range(scan_start, n):
        c_i = _finite_pos(closes[i])
        if c_i is None:
            active_th_idx = None
            active_atrp = None
            continue
        else:
            pass

        if active_th_idx is not None:
            th_close = closes[active_th_idx]
            if c_i >= th_close or (i - active_th_idx) >= max_episode_sessions:
                active_th_idx = None
                active_atrp = None
            else:
                pass
        else:
            pass

        if active_th_idx is None:
            win_lo = max(0, i - lookback_sessions + 1)
            best_high = -1.0
            cand_th = -1
            for j in range(win_lo, i + 1):
                cj = _finite_pos(closes[j])
                if cj is not None and cj >= best_high:
                    best_high = cj
                    cand_th = j
                else:
                    pass
            if cand_th < 0 or best_high <= 0.0:
                continue
            else:
                pass

            best_low = best_high
            for j in range(cand_th, i + 1):
                cj = _finite_pos(closes[j])
                if cj is not None and cj <= best_low:
                    best_low = cj
                else:
                    pass

            atrp = _atr_pct_at(cand_th)
            if atrp is None or best_low <= 0.0:
                continue
            else:
                pass
            dm_cand = math.log(best_low / best_high)
            if dm_cand <= -activation_atr_mult * atrp:
                active_th_idx = cand_th
                active_atrp = atrp
            else:
                pass
        else:
            pass

    if active_th_idx is None or active_atrp is None:
        return _inactive_window(resolved_as_of)
    else:
        pass

    th_idx = active_th_idx
    spx_high = closes[th_idx]
    t_idx = n - 1
    spx_cur = _finite_pos(closes[t_idx])
    if spx_cur is None or spx_high <= 0.0:
        return _inactive_window(resolved_as_of)
    else:
        pass

    # Latest argmin close within [T_H, t].
    spx_low = spx_high
    tl_idx = th_idx
    for j in range(th_idx, t_idx + 1):
        cj = _finite_pos(closes[j])
        if cj is not None and cj <= spx_low:
            spx_low = cj
            tl_idx = j
        else:
            pass

    d_m = math.log(spx_low / spx_high)
    u_m = math.log(spx_cur / spx_low)
    if t_idx == tl_idx or u_m < rebound_atr_mult * active_atrp:
        phase: PullbackPhase = "drawdown"
    else:
        phase = "rebound"

    return PullbackWindow(
        version=RESILIENCE_VERSION,
        active=True,
        phase=phase,
        as_of=resolved_as_of,
        t_high=bars[th_idx].date[:10],
        t_low=bars[tl_idx].date[:10],
        spx_high=spx_high,
        spx_low=spx_low,
        spx_current=spx_cur,
        spx_atr20_pct_at_high=active_atrp,
        d_m=d_m,
        u_m=u_m,
        spx_drawdown_pct=round((math.exp(d_m) - 1.0) * 100.0, 2),
        spx_rebound_pct=round((math.exp(u_m) - 1.0) * 100.0, 2),
        sessions_since_high=t_idx - th_idx,
    )


def _ma_reclaim_state(
    dates: Sequence[str],
    closes: Sequence[float],
    ma_vals: Sequence[float | None],
    th_idx: int,
    t_idx: int,
) -> tuple[MaReclaimState | None, str | None]:
    """Return `(state, reclaim_date)` over `[T_H, t]` without overloading `None`."""
    if ma_vals[t_idx] is None:
        return None, None
    else:
        pass
    if closes[t_idx] < ma_vals[t_idx]:  # type: ignore[operator]
        return "below", None
    else:
        pass

    last_below_idx: int | None = None
    any_missing = False
    for idx in range(th_idx, t_idx + 1):
        mv = ma_vals[idx]
        if mv is None:
            any_missing = True
            continue
        else:
            pass
        if closes[idx] < mv:
            last_below_idx = idx
        else:
            pass

    if last_below_idx is None:
        if any_missing:
            return None, None
        else:
            return "never_broke", None
    else:
        reclaim_idx = last_below_idx + 1
        while reclaim_idx <= t_idx and (
            ma_vals[reclaim_idx] is None or closes[reclaim_idx] < ma_vals[reclaim_idx]  # type: ignore[operator]
        ):
            reclaim_idx += 1
        if reclaim_idx <= t_idx:
            return "reclaimed", dates[reclaim_idx]
        else:
            return "below", None


def _compute_bounded_ema20(
    closes: Sequence[float],
    th_idx: int,
    t_idx: int,
) -> list[float | None]:
    """Compute bounded-warmup EMA20 on `[th_idx, t_idx]` independent of older DB depth."""
    out: list[float | None] = [None] * (t_idx + 1)
    if t_idx + 1 < EMA20_PERIOD:
        return out
    else:
        pass
    seed_start = max(0, th_idx - EMA20_WARMUP_BARS)
    seg = list(closes[seed_start : t_idx + 1])
    if any(_finite_pos(v) is None for v in seg):
        return out
    else:
        pass
    ema_seg = ema(seg, EMA20_PERIOD)
    for idx in range(th_idx, t_idx + 1):
        if idx + 1 >= EMA20_PERIOD:
            out[idx] = ema_seg[idx - seed_start]
        else:
            pass
    return out


def _compute_sma50_slice(
    closes: Sequence[float],
    th_idx: int,
    t_idx: int,
) -> list[float | None]:
    out: list[float | None] = [None] * (t_idx + 1)
    for idx in range(th_idx, t_idx + 1):
        if idx + 1 < SMA50_PERIOD:
            continue
        else:
            pass
        seg = closes[idx - SMA50_PERIOD + 1 : idx + 1]
        if any(_finite_pos(v) is None for v in seg):
            continue
        else:
            out[idx] = math.fsum(seg) / SMA50_PERIOD
    return out


def _detect_event_gaps(
    bars: Sequence[Bar],
    th_idx: int,
    t_idx: int,
    earnings_dates: Sequence[str],
    *,
    gap_threshold: float = EVENT_GAP_THRESHOLD,
) -> tuple[bool, tuple[str, ...], bool]:
    """Check `[T_H, t]` for earnings dates or single-day jumps `>= gap_threshold`."""
    t_high_str = bars[th_idx].date[:10]
    t_end_str = bars[t_idx].date[:10]
    reasons: list[str] = []
    open_missing = False

    earnings_hit = any(
        len(ed) >= 10 and t_high_str <= ed[:10] <= t_end_str for ed in earnings_dates
    )
    if earnings_hit:
        reasons.append("earnings_in_window")
    else:
        pass

    gap_hit = False
    for idx in range(th_idx, t_idx + 1):
        if idx == 0:
            continue
        else:
            pass
        prev_c = _finite_pos(bars[idx - 1].close)
        cur_c = _finite_pos(bars[idx].close)
        cur_o = _finite_pos(bars[idx].open)
        if prev_c is None or cur_c is None:
            continue
        else:
            pass
        close_move = abs(cur_c / prev_c - 1.0)
        if cur_o is None:
            open_missing = True
            day_move = close_move
        else:
            open_move = abs(cur_o / prev_c - 1.0)
            day_move = max(open_move, close_move)
        if math.isfinite(day_move) and day_move >= gap_threshold:
            gap_hit = True
        else:
            pass

    if gap_hit:
        reasons.append("price_gap_15pct")
    else:
        pass
    return bool(reasons), tuple(reasons), open_missing


def _empty_resilience(
    symbol: str,
    as_of: str | None,
    phase: PullbackPhase,
    status: ResilienceStatus,
) -> ConstituentResilience:
    return ConstituentResilience(
        symbol=symbol,
        as_of=as_of,
        phase=phase,
        resilience_status=status,
        d_i=None,
        u_i=None,
        mdd_atr=None,
        atr20_at_high=None,
        atr20_pct_at_high=None,
        d_atr=None,
        s50=None,
        rr=None,
        ema20_state=None,
        reclaim_ema20_date=None,
        sma50_state=None,
        reclaim_sma50_date=None,
        event_gap_flag=False,
        event_gap_reasons=(),
        open_missing_in_window=False,
    )


def evaluate_constituent_resilience(
    symbol: str,
    bars: Sequence[Bar],
    window: PullbackWindow,
    *,
    earnings_dates: Sequence[str] = (),
    as_of: str | None = None,
    held_atr_mult: float = HELD_ATR_MULT,
    held_path_mdd_atr_mult: float = HELD_PATH_MDD_ATR_MULT,
    gap_threshold: float = EVENT_GAP_THRESHOLD,
) -> ConstituentResilience:
    """Evaluate beta-invariant pullback depth, structural level, and recovery rate for `symbol`."""
    if (
        _finite_pos(held_atr_mult) is None
        or _finite_pos(held_path_mdd_atr_mult) is None
        or _finite_pos(gap_threshold) is None
    ):
        raise ValueError("held_atr_mult, held_path_mdd_atr_mult, and gap_threshold must be > 0")
    else:
        pass
    eff_as_of = as_of[:10] if as_of is not None else window.as_of
    if not window.active or window.t_high is None or window.t_low is None or window.as_of is None:
        return _empty_resilience(symbol, eff_as_of, "none", "inactive")
    else:
        pass

    bars_le = _slice_bars_le(bars, eff_as_of)
    if not bars_le:
        return _empty_resilience(symbol, window.as_of, window.phase, "normal")
    else:
        pass

    dates = [b.date[:10] for b in bars_le]
    date_to_idx = {d: i for i, d in enumerate(dates)}
    th_idx = date_to_idx.get(window.t_high)
    tl_idx = date_to_idx.get(window.t_low)
    t_idx = date_to_idx.get(window.as_of)
    if th_idx is None or tl_idx is None or t_idx is None or not (th_idx <= tl_idx <= t_idx):
        return _empty_resilience(symbol, window.as_of, window.phase, "normal")
    else:
        pass

    atr_pair = wilder_atr20(bars_le[: th_idx + 1])
    if atr_pair is None:
        return _empty_resilience(symbol, window.as_of, window.phase, "normal")
    else:
        pass
    atr20_abs, atr20_pct = atr_pair

    closes = [b.close for b in bars_le]
    c_th = _finite_pos(closes[th_idx])
    c_tl = _finite_pos(closes[tl_idx])
    c_t = _finite_pos(closes[t_idx])
    if c_th is None or c_tl is None or c_t is None:
        return _empty_resilience(symbol, window.as_of, window.phase, "normal")
    else:
        pass

    # Path MDD across [T_H, T_L] and post-trough [T_L, t] in frozen ATR units.
    min_pre_trough_log = 0.0
    min_post_trough_log = 0.0
    for idx in range(th_idx, t_idx + 1):
        c_d = _finite_pos(closes[idx])
        if c_d is None:
            return _empty_resilience(symbol, window.as_of, window.phase, "normal")
        else:
            step_log = math.log(c_d / c_th)
            if idx <= tl_idx and step_log < min_pre_trough_log:
                min_pre_trough_log = step_log
            else:
                pass
            if idx >= tl_idx and step_log < min_post_trough_log:
                min_post_trough_log = step_log
            else:
                pass

    d_i = math.log(c_tl / c_th)
    u_i = math.log(c_t / c_tl)
    d_cur = math.log(c_t / c_th)
    d_atr = d_cur / atr20_pct
    pre_trough_mdd_atr = min_pre_trough_log / atr20_pct
    post_trough_mdd_atr = min_post_trough_log / atr20_pct
    mdd_atr = min(pre_trough_mdd_atr, post_trough_mdd_atr)

    ema20_vals = _compute_bounded_ema20(closes, th_idx, t_idx)
    sma50_vals = _compute_sma50_slice(closes, th_idx, t_idx)
    ema20_state, reclaim_ema20_date = _ma_reclaim_state(dates, closes, ema20_vals, th_idx, t_idx)
    sma50_state, reclaim_sma50_date = _ma_reclaim_state(dates, closes, sma50_vals, th_idx, t_idx)
    sma50_now = sma50_vals[t_idx]
    s50 = (c_t - sma50_now) / atr20_abs if sma50_now is not None else None

    event_gap_flag, event_gap_reasons, open_missing = _detect_event_gaps(
        bars_le,
        th_idx,
        t_idx,
        earnings_dates,
        gap_threshold=gap_threshold,
    )

    passed_pre_path = pre_trough_mdd_atr > -held_path_mdd_atr_mult
    passed_post_path = post_trough_mdd_atr > -held_path_mdd_atr_mult
    passed_held_plus_at_trough = d_i >= 0.0 and passed_pre_path
    passed_held_at_trough = d_i > -held_atr_mult * atr20_pct and passed_pre_path

    rr: float | None = None
    if passed_held_plus_at_trough and passed_post_path and d_atr >= 0.0:
        status: ResilienceStatus = "held_plus"
    elif passed_held_at_trough and passed_post_path and d_atr > -held_atr_mult:
        status = "held"
    elif passed_held_at_trough:
        status = "broke_after_trough"
    else:
        status = "normal"
        if (
            window.phase == "rebound"
            and d_i <= -held_atr_mult * atr20_pct
            and window.u_m is not None
            and window.d_m is not None
            and window.u_m > 0.0
            and window.d_m < 0.0
        ):
            rr_raw = (u_i / abs(d_i)) / (window.u_m / abs(window.d_m))
            if math.isfinite(rr_raw):
                rr = round(rr_raw, 4)
            else:
                pass
        else:
            pass

    return ConstituentResilience(
        symbol=symbol,
        as_of=window.as_of,
        phase=window.phase,
        resilience_status=status,
        d_i=round(d_i, 6),
        u_i=round(u_i, 6),
        mdd_atr=round(mdd_atr, 4),
        atr20_at_high=round(atr20_abs, 6),
        atr20_pct_at_high=round(atr20_pct, 6),
        d_atr=round(d_atr, 4),
        s50=round(s50, 4) if s50 is not None else None,
        rr=rr,
        ema20_state=ema20_state,
        reclaim_ema20_date=reclaim_ema20_date,
        sma50_state=sma50_state,
        reclaim_sma50_date=reclaim_sma50_date,
        event_gap_flag=event_gap_flag,
        event_gap_reasons=event_gap_reasons,
        open_missing_in_window=open_missing,
    )


def resilience_sort_key(
    item: ConstituentResilience,
) -> tuple[int, float, float, str]:
    """Deterministic phase-aware lexicographic sort key (ascending tuple -> best first).

    - `drawdown`: `held_plus` -> `held` -> `normal` -> `broke_after_trough` -> missing, ordered
      by `d_atr` desc then `s50` desc.
    - `rebound`: `held_plus` (by `d_atr` desc) -> `held` (by `d_atr` desc) -> `normal` with `rr`
      (by `rr` desc, then `d_atr` desc) -> `broke_after_trough` -> missing.
    """
    neg_d_atr = -item.d_atr if item.d_atr is not None else float("inf")
    neg_s50 = -item.s50 if item.s50 is not None else float("inf")
    neg_rr = -item.rr if item.rr is not None else float("inf")

    if item.phase == "rebound":
        if item.resilience_status == "held_plus":
            return (0, neg_d_atr, neg_s50, item.symbol)
        elif item.resilience_status == "held":
            return (1, neg_d_atr, neg_s50, item.symbol)
        elif item.resilience_status == "normal" and item.rr is not None:
            return (2, neg_rr, neg_d_atr, item.symbol)
        elif item.resilience_status == "normal" and item.d_atr is not None:
            return (3, neg_d_atr, neg_s50, item.symbol)
        elif item.resilience_status == "broke_after_trough":
            return (4, neg_d_atr, neg_s50, item.symbol)
        else:
            return (5, neg_d_atr, neg_s50, item.symbol)
    else:
        if item.resilience_status == "held_plus":
            return (0, neg_d_atr, neg_s50, item.symbol)
        elif item.resilience_status == "held":
            return (1, neg_d_atr, neg_s50, item.symbol)
        elif item.resilience_status == "normal" and item.d_atr is not None:
            return (2, neg_d_atr, neg_s50, item.symbol)
        elif item.resilience_status == "broke_after_trough":
            return (3, neg_d_atr, neg_s50, item.symbol)
        else:
            return (4, neg_d_atr, neg_s50, item.symbol)
