"""9 closed, strictly causal pure-Python strategy primitives (v3.3-p2a).

Strictly pure Python (standard library + sibling `app.domain.*` only, zero I/O, zero
`pandas`/`numpy`, zero `adjclose`, `BARE_IF_LIMIT = 0`).

Shared invariants (docs/modules/strategies.md §3.3):
- Indices count trading sessions on the series' own bar axis, never calendar days.
- Window sums and standard deviations use `math.fsum` over explicit slices (never running sums)
  so results are correctly rounded and independent of history start anchor.
- Missing / non-finite / flat-bar (for ATR) inputs return `None` (never `0` or forward-filled).
- Default directional comparisons are strict (`>`), so exact ties evaluate to `False`.
- Price-based trend/return/vol/drawdown/RS primitives operate on the strictly causal forward
  total-return index (`TR_0 = 1.0`, `TR_t = TR_{t-1} * (C_t + D_t) / C_{t-1}`) when
  `return_basis == "total_return"`, with NO silent fallback to raw closes when coverage is missing.
- `atr` stays on split-adjusted raw tradeable price with ex-dividend adjustment `C_{t-1} - D_t`
  in True Range and requires real intraday range (`high > low`).
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right, insort
from collections import deque
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Literal

from app.domain import calendar as cal
from app.domain import series_core as ev
from app.domain import strategy_spec as spec_mod
from app.domain import total_return as tr
from app.domain.bars import Bar

ANNUALIZATION_FACTOR = math.sqrt(252.0)


_COMPARE_FUNCS = {
    "gt": lambda a, b: a > b,
    "ge": lambda a, b: a >= b,
    "lt": lambda a, b: a < b,
    "le": lambda a, b: a <= b,
}


def _compare_value(lhs: float, rhs: float, op: spec_mod.CompareOp) -> bool:
    return _COMPARE_FUNCS[op](lhs, rhs)


def _is_valid_positive(val: float | None) -> bool:
    return val is not None and math.isfinite(val) and val > 0.0


def _prevalidate_positive_prices(
    prices: Sequence[float | None],
) -> tuple[list[float], list[int]]:
    """Single-pass O(T) positive finite validation returning `(clean_floats, valid_run_lengths)`."""
    n = len(prices)
    clean: list[float] = [0.0] * n
    runs: list[int] = [0] * n
    run = 0
    isfinite = math.isfinite
    for t, raw in enumerate(prices):
        if raw is not None:
            fv = float(raw)
            if isfinite(fv) and fv > 0.0:
                clean[t] = fv
                run += 1
                runs[t] = run
            else:
                run = 0
        else:
            run = 0
    return clean, runs


def build_signal_close_series(
    bars: Sequence[Bar],
    dividends_by_date: Mapping[str, float],
    coverage: tr.DividendCoverageWindow | None,
    *,
    return_basis: tr.ReturnBasis,
    symbol: str = "",
) -> tuple[float, ...]:
    """Build the causal signal close series for `bars` under declared `return_basis`.

    - `total_return`: requires contiguous `coverage` spanning `[bars[0].date, bars[-1].date]` and
      no unmatched positive dividend ex-dates inside `(bars[0].date, bars[-1].date]`; computes
      the causal forward TR index via `total_return.compute_cumulative_tr_index(base=1.0)`.
    - `price_return_only`: validates strictly ascending positive closes and returns raw closes
      (ignoring any partial dividends).
    """
    if not bars:
        return ()
    else:
        pass
    label = symbol or "unknown"
    for idx in range(len(bars)):
        c = bars[idx].close
        if not math.isfinite(c) or c <= 0.0:
            raise ValueError(f"invalid_close: {label} on {bars[idx].date}: {c!r}")
        else:
            pass
        if idx > 0 and bars[idx].date <= bars[idx - 1].date:
            raise ValueError(
                f"bars_not_ascending: {label} {bars[idx - 1].date} >= {bars[idx].date}"
            )
        else:
            pass

    if return_basis == "price_return_only":
        return tuple(float(b.close) for b in bars)
    elif return_basis == "total_return":
        anchor = bars[0].date
        end = bars[-1].date
        if coverage is None or coverage.synced_from > anchor or coverage.synced_to < end:
            raise ValueError(
                f"total_return_coverage_missing: {label} dividend coverage does not span "
                f"[{anchor}, {end}]"
            )
        else:
            pass
        bar_dates = frozenset(b.date for b in bars)
        for ex_d, raw_div in dividends_by_date.items():
            div_val = float(raw_div)
            if not math.isfinite(div_val) or div_val < 0.0:
                raise ValueError(f"invalid_dividend: {label} on {ex_d}: {raw_div!r}")
            else:
                pass
            if div_val > 0.0 and anchor < ex_d <= end and ex_d not in bar_dates:
                raise ValueError(
                    f"unmatched_dividend_ex_date: {label} dividend on {ex_d} absent from bars"
                )
            else:
                pass
        tr_points = tr.compute_cumulative_tr_index(bars, dividends_by_date, base=1.0)
        return tuple(val for _, val in tr_points)
    else:
        raise ValueError(f"unsupported return_basis: {return_basis!r}")


def eval_close_above_sma(
    prices: Sequence[float | None],
    window: int,
) -> tuple[bool | None, ...]:
    """Primitive 1: `P_t > fsum(P[t - window + 1 .. t]) / window`, first defined at `window - 1`."""
    if window < 2:
        raise ValueError(f"close_above_sma window must be >= 2, got {window}")
    else:
        pass
    n = len(prices)
    out: list[bool | None] = [None] * n
    if n < window:
        return tuple(out)
    else:
        pass
    clean, runs = _prevalidate_positive_prices(prices)
    fsum = math.fsum
    inv_w = 1.0 / window
    # Keep exact `fsum(...) / window` division for bit-exact v1.0-v1.2 ledger continuity.
    _ = inv_w
    for t in range(window - 1, n):
        if runs[t] >= window:
            sma = fsum(clean[t - window + 1 : t + 1]) / window
            out[t] = clean[t] > sma
        else:
            out[t] = None
    return tuple(out)


def compute_ema(
    prices: Sequence[float | None],
    span: int,
) -> tuple[float | None, ...]:
    """Causal EMA seeded with plain SMA of first contiguous `span` valid prices (alpha=2/(n+1))."""
    if span < 2:
        raise ValueError(f"ema span must be >= 2, got {span}")
    else:
        pass
    n = len(prices)
    out: list[float | None] = [None] * n
    alpha = 2.0 / (span + 1.0)
    one_minus_alpha = 1.0 - alpha
    ema_val: float | None = None
    seed_buf: list[float] = []

    for t in range(n):
        cur = prices[t]
        if not _is_valid_positive(cur):
            ema_val = None
            seed_buf.clear()
            out[t] = None
        else:
            fcur = float(cur)  # type: ignore[arg-type]
            if ema_val is None:
                seed_buf.append(fcur)
                if len(seed_buf) == span:
                    ema_val = math.fsum(seed_buf) / span
                    out[t] = ema_val
                else:
                    out[t] = None
            else:
                ema_val = alpha * fcur + one_minus_alpha * ema_val
                out[t] = ema_val
    return tuple(out)


def eval_ema_cross(
    prices: Sequence[float | None],
    fast: int,
    slow: int,
) -> tuple[bool | None, ...]:
    """Primitive 2: `EMA_fast(t) > EMA_slow(t)`, first defined at `slow - 1`."""
    if fast < 2 or slow <= fast:
        raise ValueError(f"ema_cross requires 2 <= fast < slow, got fast={fast}, slow={slow}")
    else:
        pass
    ema_f = compute_ema(prices, fast)
    ema_s = compute_ema(prices, slow)
    out: list[bool | None] = [None] * len(prices)
    for t in range(len(prices)):
        vf = ema_f[t]
        vs = ema_s[t]
        if vf is None or vs is None:
            out[t] = None
        else:
            out[t] = vf > vs
    return tuple(out)


def eval_tsmom(
    prices: Sequence[float | None],
    lookback: int,
    skip_days: int = 0,
) -> tuple[bool | None, ...]:
    """Primitive 3: `(P_{t - skip_days} / P_{t - lookback} - 1) > 0`, defined from `lookback`."""
    if lookback < 2 or skip_days < 0 or skip_days >= lookback:
        raise ValueError(
            f"tsmom requires lookback >= 2 and 0 <= skip_days < lookback, "
            f"got lookback={lookback}, skip_days={skip_days}"
        )
    else:
        pass
    n = len(prices)
    out: list[bool | None] = [None] * n
    for t in range(lookback, n):
        p_end = prices[t - skip_days]
        p_start = prices[t - lookback]
        if not _is_valid_positive(p_end) or not _is_valid_positive(p_start):
            out[t] = None
        else:
            out[t] = float(p_end) > float(p_start)  # type: ignore[arg-type]
    return tuple(out)


def eval_donchian_breakout(
    prices: Sequence[float | None],
    entry_n: int,
    exit_n: int,
) -> tuple[bool | None, ...]:
    """Primitive 4: close-only stateful Donchian latch on strictly prior windows `[t-n .. t-1]`.

    Starts at `False` (flat). First defined at `entry_n`.
    `True` if `P_t > max(P[t-entry_n .. t-1])`; `False` if `P_t < min(P[t-exit_n .. t-1])`;
    otherwise retains prior state. Resets to `False` and outputs `None` across invalid gaps.
    """
    if exit_n < 2 or entry_n < exit_n:
        raise ValueError(
            f"donchian_breakout requires 2 <= exit_n <= entry_n, "
            f"got entry_n={entry_n}, exit_n={exit_n}"
        )
    else:
        pass
    n = len(prices)
    out: list[bool | None] = [None] * n
    if n <= entry_n:
        return tuple(out)
    else:
        pass
    clean, runs = _prevalidate_positive_prices(prices)
    # O(T) monotonic deques tracking rolling max/min over [t-entry_n..t-1] and [t-exit_n..t-1].
    max_dq: deque[int] = deque()
    min_dq: deque[int] = deque()
    req_run = entry_n + 1
    state = False

    for t in range(n):
        if t >= entry_n:
            while max_dq and max_dq[0] < t - entry_n:
                max_dq.popleft()
            while min_dq and min_dq[0] < t - exit_n:
                min_dq.popleft()
            if runs[t] < req_run:
                state = False
                out[t] = None
            else:
                fcur = clean[t]
                hi = clean[max_dq[0]]
                lo = clean[min_dq[0]]
                if fcur > hi:
                    state = True
                elif fcur < lo:
                    state = False
                else:
                    pass
                out[t] = state
        else:
            pass

        if runs[t] > 0:
            v = clean[t]
            while max_dq and clean[max_dq[-1]] <= v:
                max_dq.pop()
            max_dq.append(t)
            while min_dq and clean[min_dq[-1]] >= v:
                min_dq.pop()
            min_dq.append(t)
        else:
            max_dq.clear()
            min_dq.clear()
    return tuple(out)


def eval_realized_vol(
    prices: Sequence[float | None],
    window: int,
) -> tuple[float | None, ...]:
    """Primitive 5 (numeric): annualized sample stdev (`ddof=1`) of log returns in percent.

    First defined at index `window` (uses `window` log returns over `P[t - window .. t]`).
    Uses single-pass O(T) pre-validation and precomputed `log(P_t / P_{t-1})` with exact
    `math.fsum` over each slice for bit-identical v1.0-v1.2 parity.
    """
    if window < 2:
        raise ValueError(f"realized_vol window must be >= 2, got {window}")
    else:
        pass
    n = len(prices)
    out: list[float | None] = [None] * n
    if n <= window:
        return tuple(out)
    else:
        pass
    clean, runs = _prevalidate_positive_prices(prices)
    lrs: list[float] = [0.0] * n
    log = math.log
    for t in range(1, n):
        if runs[t] >= 2:
            lrs[t] = log(clean[t] / clean[t - 1])
        else:
            pass
    fsum = math.fsum
    sqrt = math.sqrt
    denom = window - 1
    req_run = window + 1
    for t in range(window, n):
        if runs[t] >= req_run:
            w_lrs = lrs[t - window + 1 : t + 1]
            mean_lr = fsum(w_lrs) / window
            var = fsum((r - mean_lr) ** 2 for r in w_lrs) / denom
            out[t] = sqrt(max(0.0, var)) * ANNUALIZATION_FACTOR * 100.0
        else:
            out[t] = None
    return tuple(out)


def eval_realized_vol_signal(
    prices: Sequence[float | None],
    window: int,
    *,
    op: spec_mod.CompareOp,
    threshold_pct: int | None = None,
    pct_lookback: int | None = None,
    pct_threshold: float | None = None,
    precomputed_vols: Sequence[float | None] | None = None,
) -> tuple[bool | None, ...]:
    """Primitive 5 (boolean): fixed annualized vol threshold OR rolling causal percentile."""
    vols = precomputed_vols if precomputed_vols is not None else eval_realized_vol(prices, window)
    n = len(vols)
    out: list[bool | None] = [None] * n

    if threshold_pct is not None:
        thr = float(threshold_pct)
        for t in range(n):
            v = vols[t]
            if v is None:
                out[t] = None
            else:
                out[t] = _compare_value(v, thr, op)
        return tuple(out)
    elif pct_lookback is not None and pct_threshold is not None:
        if pct_lookback < 2:
            raise ValueError(f"pct_lookback must be >= 2, got {pct_lookback}")
        else:
            pass
        m = pct_lookback
        pthr = float(pct_threshold)
        sw: list[float] = []
        win_q: deque[float] = deque()
        for t in range(n):
            cur = vols[t]
            if len(sw) == m and cur is not None:
                fcur = float(cur)
                lo = bisect_left(sw, fcur)
                hi = bisect_right(sw, fcur)
                pct_t = (lo + 0.5 * (hi - lo)) / m
                out[t] = _compare_value(pct_t, pthr, op)
            else:
                out[t] = None

            if cur is None:
                sw.clear()
                win_q.clear()
            else:
                fcur = float(cur)
                win_q.append(fcur)
                insort(sw, fcur)
                if len(win_q) > m:
                    old_v = win_q.popleft()
                    sw.pop(bisect_left(sw, old_v))
                else:
                    pass
        return tuple(out)
    else:
        raise ValueError(
            "realized_vol_signal requires threshold_pct OR (pct_lookback, pct_threshold)"
        )


def eval_atr(
    bars: Sequence[Bar],
    dividends_by_date: Mapping[str, float],
    window: int,
) -> tuple[float | None, ...]:
    """Primitive 6 (numeric): Wilder-smoothed ATR on raw split-adjusted tradeable prices.

    Ex-dividend adjustment reduces prior close by cash dividend (`C_{t-1} - D_t`) inside True
    Range so dividend drops never create artificial volatility spikes. Requires real intraday
    range (`has_real_open(bar) == True`, i.e. `high > low`); flat bars yield `None`
    (`atr_requires_real_range`) and reset the Wilder seed.
    """
    if window < 2:
        raise ValueError(f"atr window must be >= 2, got {window}")
    else:
        pass
    n = len(bars)
    out: list[float | None] = [None] * n
    if n <= window:
        return tuple(out)
    else:
        pass

    atr_val: float | None = None
    seed_trs: list[float] = []

    for t in range(1, n):
        prev_b = bars[t - 1]
        cur_b = bars[t]
        div_raw = dividends_by_date.get(cur_b.date, 0.0)
        div_t = float(div_raw)
        if not math.isfinite(div_t) or div_t < 0.0:
            raise ValueError(f"invalid dividend for ATR on {cur_b.date}: {div_raw!r}")
        else:
            pass

        if not tr.has_real_open(cur_b) or not math.isfinite(prev_b.close) or prev_b.close <= 0.0:
            atr_val = None
            seed_trs.clear()
            out[t] = None
        else:
            adj_prev_c = prev_b.close - div_t
            if adj_prev_c <= 0.0:
                raise ValueError(
                    f"invalid_ex_div_prev_close: {cur_b.date} prev_close={prev_b.close} "
                    f"<= div={div_t}"
                )
            else:
                pass
            tr_t = max(
                cur_b.high - cur_b.low,
                abs(cur_b.high - adj_prev_c),
                abs(cur_b.low - adj_prev_c),
            )
            if atr_val is None:
                seed_trs.append(tr_t)
                if len(seed_trs) == window:
                    atr_val = math.fsum(seed_trs) / window
                    out[t] = atr_val
                else:
                    out[t] = None
            else:
                atr_val = (atr_val * (window - 1) + tr_t) / window
                out[t] = atr_val
    return tuple(out)


def eval_atr_pct_signal(
    bars: Sequence[Bar],
    dividends_by_date: Mapping[str, float],
    window: int,
    *,
    op: spec_mod.CompareOp,
    threshold_pct: int,
) -> tuple[bool | None, ...]:
    """Primitive 6 (boolean): scale-invariant `(ATR_t / C_t) * 100` threshold comparison."""
    atrs = eval_atr(bars, dividends_by_date, window)
    thr = float(threshold_pct)
    out: list[bool | None] = [None] * len(bars)
    for t, atr_v in enumerate(atrs):
        c = bars[t].close
        if atr_v is None or not math.isfinite(c) or c <= 0.0:
            out[t] = None
        else:
            atr_pct = (atr_v / c) * 100.0
            out[t] = _compare_value(atr_pct, thr, op)
    return tuple(out)


def eval_drawdown_from_high(
    prices: Sequence[float | None],
    window: int,
) -> tuple[float | None, ...]:
    """Primitive 7 (numeric): rolling drawdown from `window`-session high (`<= 0`, in percent).

    Matches `events._precompute_rolling_drawdowns` byte-for-byte on complete positive series.
    """
    if window < 2:
        raise ValueError(f"drawdown_from_high window must be >= 2, got {window}")
    else:
        pass
    n = len(prices)
    if n < window:
        return tuple([None] * n)
    else:
        pass

    if all(_is_valid_positive(v) for v in prices):
        clean = [float(v) for v in prices]  # type: ignore[arg-type]
        return tuple(ev._precompute_rolling_drawdowns(clean, window))
    else:
        out: list[float | None] = [None] * n
        for t in range(window - 1, n):
            win = prices[t - window + 1 : t + 1]
            if not all(_is_valid_positive(v) for v in win):
                out[t] = None
            else:
                clean_win = [float(v) for v in win]  # type: ignore[arg-type]
                peak = max(clean_win)
                out[t] = (clean_win[-1] - peak) / peak * 100.0
        return tuple(out)


def eval_drawdown_signal(
    prices: Sequence[float | None],
    window: int,
    *,
    op: spec_mod.CompareOp,
    threshold_pct: int,
) -> tuple[bool | None, ...]:
    """Primitive 7 (boolean): compare rolling drawdown (`<= 0`, %) against `threshold_pct < 0`."""
    dds = eval_drawdown_from_high(prices, window)
    thr = float(threshold_pct)
    out: list[bool | None] = [None] * len(dds)
    for t, dd_v in enumerate(dds):
        if dd_v is None:
            out[t] = None
        else:
            out[t] = _compare_value(dd_v, thr, op)
    return tuple(out)


def eval_rel_strength(
    prices: Sequence[float | None],
    benchmark_prices: Sequence[float | None],
    window: int,
) -> tuple[float | None, ...]:
    """Primitive 8 (numeric): symmetric log-ratio momentum `ln(P_t/P_{t-n}) - ln(B_t/B_{t-n})`."""
    if window < 2:
        raise ValueError(f"rel_strength window must be >= 2, got {window}")
    else:
        pass
    if len(prices) != len(benchmark_prices):
        raise ValueError(
            f"rel_strength length mismatch: asset={len(prices)} != "
            f"benchmark={len(benchmark_prices)}"
        )
    else:
        pass
    n = len(prices)
    out: list[float | None] = [None] * n
    for t in range(window, n):
        p_cur = prices[t]
        p_old = prices[t - window]
        b_cur = benchmark_prices[t]
        b_old = benchmark_prices[t - window]
        if (
            not _is_valid_positive(p_cur)
            or not _is_valid_positive(p_old)
            or not _is_valid_positive(b_cur)
            or not _is_valid_positive(b_old)
        ):
            out[t] = None
        else:
            out[t] = math.log(float(p_cur) / float(p_old)) - math.log(  # type: ignore[arg-type]
                float(b_cur) / float(b_old)  # type: ignore[arg-type]
            )
    return tuple(out)


def eval_rel_strength_signal(
    prices: Sequence[float | None],
    benchmark_prices: Sequence[float | None],
    window: int,
) -> tuple[bool | None, ...]:
    """Primitive 8 (boolean): `rel_strength(t) > 0` (strict `>`, tie is `False`)."""
    scores = eval_rel_strength(prices, benchmark_prices, window)
    out: list[bool | None] = [None] * len(scores)
    for t, score in enumerate(scores):
        if score is None:
            out[t] = None
        else:
            out[t] = score > 0.0
    return tuple(out)


def eval_event_ref(
    dates: Sequence[str],
    entry_statuses: Mapping[str, str | None],
    hold_days: int,
    *,
    exit_statuses: Mapping[str, str | None] | None = None,
) -> tuple[bool | None, ...]:
    """Primitive 9: Merkle-locked event window `[trigger_idx, trigger_idx + hold_days - 1]`.

    - New triggers extend the active window to the later end index.
    - If `exit_statuses` triggers on day `t`, the window closes immediately (**exit wins over an
      entry on the same day**).
    - Upstream `insufficient_data` or missing (`None`) status propagates as `None` (never `False`).
    """
    if hold_days < 1:
        raise ValueError(f"event_ref hold_days must be >= 1, got {hold_days}")
    else:
        pass
    out: list[bool | None] = [None] * len(dates)
    active_until_idx: int | None = None
    unknown_until_idx: int | None = None

    for idx, d in enumerate(dates):
        en_st = entry_statuses.get(d)
        ex_st = exit_statuses.get(d) if exit_statuses is not None else "not_triggered"
        if en_st not in {"triggered", "not_triggered"} or ex_st not in {
            "triggered",
            "not_triggered",
        }:
            # Unknown entry/exit contaminates [idx .. idx + hold_days - 1], which strictly covers
            # any earlier active window since j < idx => j + hold_days - 1 < idx + hold_days - 1.
            active_until_idx = None
            contam_end = idx + hold_days - 1
            if unknown_until_idx is None or contam_end > unknown_until_idx:
                unknown_until_idx = contam_end
            else:
                pass
            out[idx] = None
        else:
            if en_st == "triggered":
                new_end = idx + hold_days - 1
                if active_until_idx is None or new_end > active_until_idx:
                    active_until_idx = new_end
                else:
                    pass
            else:
                pass
            if exit_statuses is not None and ex_st == "triggered":
                active_until_idx = None
            else:
                pass
            if unknown_until_idx is not None and idx <= unknown_until_idx:
                out[idx] = None
            elif active_until_idx is not None and idx <= active_until_idx:
                out[idx] = True
            else:
                out[idx] = False
    return tuple(out)


def align_causal_macro_series(
    calendar: Sequence[str],
    points: Sequence[tuple[str, float]],
    *,
    avail_rule: cal.AvailRule,
    cadence: Literal["daily", "weekly", "monthly"],
) -> tuple[float | None, ...]:
    """Causally align macro observations to NYSE `calendar` with `AvailRule` + max lag check.

    For each session `d` in `calendar`, selects the latest finite observation `(obs_d, val)`
    satisfying `available_on(obs_d, avail_rule) <= d` AND calendar-day lag
    `0 <= (d - obs_d) <= MAX_LAG_DAYS[cadence]`. Returns `None` whenever no timely causal
    observation exists (never fills forward past `MAX_LAG_DAYS` or peeks at unreleased points).
    """
    if cadence not in ev.MAX_LAG_DAYS:
        raise ValueError(f"unsupported macro cadence: {cadence!r}")
    else:
        pass
    n_cal = len(calendar)
    if n_cal == 0:
        return ()
    else:
        pass
    if not points:
        return tuple([None] * n_cal)
    else:
        pass

    max_lag = ev.MAX_LAG_DAYS[cadence]
    cleaned: dict[str, float] = {}
    for raw_d, raw_v in points:
        fv = float(raw_v)
        if not math.isfinite(fv):
            continue
        else:
            cleaned[raw_d[:10]] = fv
    if not cleaned:
        return tuple([None] * n_cal)
    else:
        pass

    entries: list[tuple[str, int, float]] = []
    for obs_d, fv in sorted(cleaned.items()):
        avail_d = cal.available_on(obs_d, avail_rule)
        obs_ord = date.fromisoformat(obs_d).toordinal()
        entries.append((avail_d, obs_ord, fv))
    entries.sort(key=lambda item: (item[0], item[1]))

    out: list[float | None] = []
    ptr = 0
    n_pts = len(entries)
    best_obs_ord: int | None = None
    best_val: float | None = None
    for d in calendar:
        d_iso = d[:10]
        while ptr < n_pts and entries[ptr][0] <= d_iso:
            _, e_obs_ord, e_val = entries[ptr]
            if best_obs_ord is None or e_obs_ord >= best_obs_ord:
                best_obs_ord = e_obs_ord
                best_val = e_val
            else:
                pass
            ptr += 1
        if best_obs_ord is None or best_val is None:
            out.append(None)
        else:
            lag_days = date.fromisoformat(d_iso).toordinal() - best_obs_ord
            if lag_days < 0 or lag_days > max_lag:
                out.append(None)
            else:
                out.append(best_val)
    return tuple(out)


def eval_series_level(
    values: Sequence[float | None],
    op: spec_mod.CompareOp,
    threshold: float,
) -> tuple[bool | None, ...]:
    """Primitive 10 (`strategy/3`): compare aligned causal macro series against signed level."""
    thr = float(threshold)
    if not math.isfinite(thr):
        raise ValueError(f"series_level threshold must be finite, got {threshold!r}")
    else:
        pass
    out: list[bool | None] = [None] * len(values)
    for t, raw_v in enumerate(values):
        if raw_v is None:
            out[t] = None
        else:
            fv = float(raw_v)
            if not math.isfinite(fv):
                out[t] = None
            else:
                out[t] = _compare_value(fv, thr, op)
    return tuple(out)


def eval_series_percentile(
    values: Sequence[float | None],
    op: spec_mod.CompareOp,
    pct_lookback: int,
    pct_threshold: float,
) -> tuple[bool | None, ...]:
    """Primitive 11 (`strategy/3`): strictly causal rolling percentile on `[t-L+1 .. t]`.

    Uses exact symmetric mid-rank `(count(< v) + (count(== v) - 1) / 2) / (L - 1)` in `[0, 1]`
    in `O(N log L)` time. Returns `None` whenever any element in `[t - L + 1 .. t]` is `None`
    or non-finite.
    """
    if pct_lookback < 2:
        raise ValueError(f"series_percentile pct_lookback must be >= 2, got {pct_lookback}")
    else:
        pass
    pthr = float(pct_threshold)
    if not math.isfinite(pthr):
        raise ValueError(f"series_percentile pct_threshold must be finite, got {pct_threshold!r}")
    else:
        pass

    n = len(values)
    out: list[bool | None] = [None] * n
    sw: list[float] = []
    win_q: deque[float] = deque()
    denom = float(pct_lookback - 1)

    for t, raw_v in enumerate(values):
        if raw_v is None:
            sw.clear()
            win_q.clear()
            out[t] = None
        else:
            cur = float(raw_v)
            if not math.isfinite(cur):
                sw.clear()
                win_q.clear()
                out[t] = None
            else:
                win_q.append(cur)
                insort(sw, cur)
                if len(win_q) > pct_lookback:
                    old_val = win_q.popleft()
                    sw.pop(bisect_left(sw, old_val))
                else:
                    pass
                if len(sw) == pct_lookback:
                    lo = bisect_left(sw, cur)
                    hi = bisect_right(sw, cur)
                    ties = hi - lo
                    pct_t = (lo + (ties - 1) * 0.5) / denom
                    out[t] = _compare_value(pct_t, pthr, op)
                else:
                    out[t] = None
    return tuple(out)


def evaluate_primitive_node(
    node: spec_mod.PrimitiveNode,
    dates: Sequence[str],
    signal_closes_by_symbol: Mapping[str, Sequence[float | None]],
    bars_by_symbol: Mapping[str, Sequence[Bar]],
    dividends_by_symbol: Mapping[str, Mapping[str, float]],
    event_timelines: Mapping[str, Mapping[str, str | None]],
    *,
    leg_symbol: str | None = None,
    aligned_macro_series: Mapping[str, Sequence[float | None]] | None = None,
    prim_cache: dict[tuple[object, ...], object] | None = None,
) -> tuple[bool | None, ...]:
    """Evaluate a single validated `PrimitiveNode` across `dates`."""
    if node.kind == "event_ref":
        ek = node.event_key or ""
        en_map = event_timelines.get(ek)
        if en_map is None:
            return tuple([None] * len(dates))
        else:
            pass
        ex_ek = node.exit_event_ref.event_key if node.exit_event_ref is not None else None
        ex_map: Mapping[str, str | None] | None = None
        if ex_ek is not None:
            ex_map = event_timelines.get(ex_ek)
            if ex_map is None:
                return tuple([None] * len(dates))
            else:
                pass
        else:
            pass
        h_days = int(node.hold_days or 1)
        ck: tuple[object, ...] = ("event_ref", ek, ex_ek, h_days)
        if prim_cache is not None and ck in prim_cache:
            return prim_cache[ck]  # type: ignore[return-value]
        else:
            res = eval_event_ref(dates, en_map, h_days, exit_statuses=ex_map)
            if prim_cache is not None:
                prim_cache[ck] = res
            else:
                pass
            return res
    elif node.kind in {"series_level", "series_percentile"}:
        sk = node.series_key or ""
        m_seq = aligned_macro_series.get(sk) if aligned_macro_series is not None else None
        if m_seq is None or len(m_seq) != len(dates):
            return tuple([None] * len(dates))
        elif node.kind == "series_level":
            op = node.op or "lt"
            thr = float(node.threshold if node.threshold is not None else 0.0)
            ck = ("series_level", sk, op, thr)
            if prim_cache is not None and ck in prim_cache:
                return prim_cache[ck]  # type: ignore[return-value]
            else:
                res = eval_series_level(m_seq, op, thr)
                if prim_cache is not None:
                    prim_cache[ck] = res
                else:
                    pass
                return res
        else:
            op = node.op or "lt"
            plb = int(node.pct_lookback or 20)
            pth = float(node.pct_threshold if node.pct_threshold is not None else 0.5)
            ck = ("series_percentile", sk, op, plb, pth)
            if prim_cache is not None and ck in prim_cache:
                return prim_cache[ck]  # type: ignore[return-value]
            else:
                res = eval_series_percentile(m_seq, op, plb, pth)
                if prim_cache is not None:
                    prim_cache[ck] = res
                else:
                    pass
                return res
    else:
        pass

    sym = leg_symbol if node.symbol == "$leg" else node.symbol
    if not sym:
        raise ValueError(f"unresolved symbol in primitive node {node.kind}")
    else:
        pass

    if node.kind == "atr":
        bars = bars_by_symbol.get(sym)
        if bars is None or len(bars) != len(dates):
            return tuple([None] * len(dates))
        else:
            w = int(node.window or 14)
            op = node.op or "gt"
            thr_pct = int(node.threshold_pct or 1)
            ck = ("atr_sig", sym, w, op, thr_pct)
            if prim_cache is not None and ck in prim_cache:
                return prim_cache[ck]  # type: ignore[return-value]
            else:
                atr_ck = ("atr_num", sym, w)
                if prim_cache is not None and atr_ck in prim_cache:
                    atrs: tuple[float | None, ...] = prim_cache[atr_ck]  # type: ignore[assignment]
                else:
                    atrs = eval_atr(bars, dividends_by_symbol.get(sym, {}), w)
                    if prim_cache is not None:
                        prim_cache[atr_ck] = atrs
                    else:
                        pass
                thr_f = float(thr_pct)
                out_atr: list[bool | None] = [None] * len(bars)
                for t, atr_v in enumerate(atrs):
                    c = bars[t].close
                    if atr_v is None or not math.isfinite(c) or c <= 0.0:
                        out_atr[t] = None
                    else:
                        out_atr[t] = _compare_value((atr_v / c) * 100.0, thr_f, op)
                res = tuple(out_atr)
                if prim_cache is not None:
                    prim_cache[ck] = res
                else:
                    pass
                return res
    else:
        pass

    prices = signal_closes_by_symbol.get(sym)
    if prices is None or len(prices) != len(dates):
        return tuple([None] * len(dates))
    else:
        pass

    if node.kind == "close_above_sma":
        w = int(node.window or 2)
        ck = ("close_above_sma", sym, w)
        if prim_cache is not None and ck in prim_cache:
            return prim_cache[ck]  # type: ignore[return-value]
        else:
            res = eval_close_above_sma(prices, w)
            if prim_cache is not None:
                prim_cache[ck] = res
            else:
                pass
            return res
    elif node.kind == "ema_cross":
        fast = int(node.fast or 2)
        slow = int(node.slow or 3)
        ck = ("ema_cross", sym, fast, slow)
        if prim_cache is not None and ck in prim_cache:
            return prim_cache[ck]  # type: ignore[return-value]
        else:
            if fast < 2 or slow <= fast:
                raise ValueError(
                    f"ema_cross requires 2 <= fast < slow, got fast={fast}, slow={slow}"
                )
            else:
                pass
            ef_ck = ("ema_num", sym, fast)
            es_ck = ("ema_num", sym, slow)
            if prim_cache is not None and ef_ck in prim_cache:
                ema_f: tuple[float | None, ...] = prim_cache[ef_ck]  # type: ignore[assignment]
            else:
                ema_f = compute_ema(prices, fast)
                if prim_cache is not None:
                    prim_cache[ef_ck] = ema_f
                else:
                    pass
            if prim_cache is not None and es_ck in prim_cache:
                ema_s: tuple[float | None, ...] = prim_cache[es_ck]  # type: ignore[assignment]
            else:
                ema_s = compute_ema(prices, slow)
                if prim_cache is not None:
                    prim_cache[es_ck] = ema_s
                else:
                    pass
            out_ema: list[bool | None] = [None] * len(prices)
            for t in range(len(prices)):
                vf = ema_f[t]
                vs = ema_s[t]
                if vf is None or vs is None:
                    out_ema[t] = None
                else:
                    out_ema[t] = vf > vs
            res = tuple(out_ema)
            if prim_cache is not None:
                prim_cache[ck] = res
            else:
                pass
            return res
    elif node.kind == "tsmom":
        lb = int(node.lookback or 2)
        sk_d = int(node.skip_days or 0)
        ck = ("tsmom", sym, lb, sk_d)
        if prim_cache is not None and ck in prim_cache:
            return prim_cache[ck]  # type: ignore[return-value]
        else:
            res = eval_tsmom(prices, lb, sk_d)
            if prim_cache is not None:
                prim_cache[ck] = res
            else:
                pass
            return res
    elif node.kind == "donchian_breakout":
        en = int(node.entry_n or 2)
        ex = int(node.exit_n or 2)
        ck = ("donchian_breakout", sym, en, ex)
        if prim_cache is not None and ck in prim_cache:
            return prim_cache[ck]  # type: ignore[return-value]
        else:
            res = eval_donchian_breakout(prices, en, ex)
            if prim_cache is not None:
                prim_cache[ck] = res
            else:
                pass
            return res
    elif node.kind == "realized_vol":
        w = int(node.window or 2)
        op = node.op or "gt"
        ck = (
            "realized_vol_sig",
            sym,
            w,
            op,
            node.threshold_pct,
            node.pct_lookback,
            node.pct_threshold,
        )
        if prim_cache is not None and ck in prim_cache:
            return prim_cache[ck]  # type: ignore[return-value]
        else:
            rv_ck = ("realized_vol_num", sym, w)
            if prim_cache is not None and rv_ck in prim_cache:
                vols: tuple[float | None, ...] = prim_cache[rv_ck]  # type: ignore[assignment]
            else:
                vols = eval_realized_vol(prices, w)
                if prim_cache is not None:
                    prim_cache[rv_ck] = vols
                else:
                    pass
            res = eval_realized_vol_signal(
                prices,
                w,
                op=op,
                threshold_pct=node.threshold_pct,
                pct_lookback=node.pct_lookback,
                pct_threshold=node.pct_threshold,
                precomputed_vols=vols,
            )
            if prim_cache is not None:
                prim_cache[ck] = res
            else:
                pass
            return res
    elif node.kind == "drawdown_from_high":
        w = int(node.window or 2)
        op = node.op or "le"
        thr_pct = int(node.threshold_pct or -10)
        ck = ("drawdown_from_high", sym, w, op, thr_pct)
        if prim_cache is not None and ck in prim_cache:
            return prim_cache[ck]  # type: ignore[return-value]
        else:
            res = eval_drawdown_signal(prices, w, op=op, threshold_pct=thr_pct)
            if prim_cache is not None:
                prim_cache[ck] = res
            else:
                pass
            return res
    else:
        bench_sym = node.benchmark or ""
        bench_prices = signal_closes_by_symbol.get(bench_sym)
        if bench_prices is None or len(bench_prices) != len(dates):
            return tuple([None] * len(dates))
        else:
            w = int(node.window or 2)
            ck = ("rel_strength_sig", sym, bench_sym, w)
            if prim_cache is not None and ck in prim_cache:
                return prim_cache[ck]  # type: ignore[return-value]
            else:
                res = eval_rel_strength_signal(prices, bench_prices, w)
                if prim_cache is not None:
                    prim_cache[ck] = res
                else:
                    pass
                return res


def evaluate_signal_tree(
    node: spec_mod.SignalNode,
    dates: Sequence[str],
    signal_closes_by_symbol: Mapping[str, Sequence[float | None]],
    bars_by_symbol: Mapping[str, Sequence[Bar]],
    dividends_by_symbol: Mapping[str, Mapping[str, float]],
    event_timelines: Mapping[str, Mapping[str, str | None]],
    *,
    leg_symbol: str | None = None,
    aligned_macro_series: Mapping[str, Sequence[float | None]] | None = None,
    prim_cache: dict[tuple[object, ...], object] | None = None,
) -> tuple[bool | None, ...]:
    """Evaluate a closed `SignalNode` tree across `dates` (fail-closed `None` propagation)."""
    if isinstance(node, spec_mod.PrimitiveNode):
        return evaluate_primitive_node(
            node,
            dates,
            signal_closes_by_symbol,
            bars_by_symbol,
            dividends_by_symbol,
            event_timelines,
            leg_symbol=leg_symbol,
            aligned_macro_series=aligned_macro_series,
            prim_cache=prim_cache,
        )
    else:
        child_series = [
            evaluate_signal_tree(
                c,
                dates,
                signal_closes_by_symbol,
                bars_by_symbol,
                dividends_by_symbol,
                event_timelines,
                leg_symbol=leg_symbol,
                aligned_macro_series=aligned_macro_series,
                prim_cache=prim_cache,
            )
            for c in node.children
        ]
        n = len(dates)
        out: list[bool | None] = [None] * n
        for t in range(n):
            vals = [s[t] for s in child_series]
            if any(v is None for v in vals):
                out[t] = None
            elif node.op == "not":
                out[t] = not bool(vals[0])
            elif node.op == "and":
                out[t] = all(bool(v) for v in vals)
            elif node.op == "or":
                out[t] = any(bool(v) for v in vals)
            else:
                k_req = int(node.k or 1)
                out[t] = sum(1 for v in vals if bool(v)) >= k_req
        return tuple(out)


__all__ = [
    "ANNUALIZATION_FACTOR",
    "align_causal_macro_series",
    "build_signal_close_series",
    "compute_ema",
    "eval_atr",
    "eval_atr_pct_signal",
    "eval_close_above_sma",
    "eval_donchian_breakout",
    "eval_drawdown_from_high",
    "eval_drawdown_signal",
    "eval_ema_cross",
    "eval_event_ref",
    "eval_realized_vol",
    "eval_realized_vol_signal",
    "eval_rel_strength",
    "eval_rel_strength_signal",
    "eval_series_level",
    "eval_series_percentile",
    "eval_tsmom",
    "evaluate_primitive_node",
    "evaluate_signal_tree",
]
