"""Vectorized NumPy Strategy Verification Engine (`strategy-proto-v1.3`, Wave 3).

Authorized numerical domain module under PRD v6.0 & `GOVERNANCE.md` §2.2 (alongside
`quant_math.py`, `regime_stability.py`, and `monte_carlo.py`):
- Strictly zero I/O, zero outer-layer imports, zero `adjclose`, zero global RNG,
  zero global mutable state, `BARE_IF_LIMIT = 0`, fail-closed (`None`, never `NaN`/`Inf`).
- Frozen `strategy-proto-v1.0`/`v1.1`/`v1.2` stdlib modules remain 100% pure stdlib for
  byte-continuous SHA-256 ledger history; `strategy-proto-v1.3` gates all NumPy-vectorized
  primitives, batched BLAS/`einsum` matched nulls, fast Stage-A plateau, and NumPy covariance
  behind its own explicit protocol version (`STRATEGY_PROTOCOL_VERSION_V1_3`).
- Deterministic random draws derive seeds via SHA-256 into local
  `np.random.Generator(np.random.PCG64(seed_int))` with single-threaded BLAS
  (`OPENBLAS_NUM_THREADS=1`).
"""

from __future__ import annotations

import hashlib
import math
import operator
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from app.domain import strategy_engine as eng
from app.domain import strategy_primitives as prim
from app.domain import strategy_spec as sp
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain._sv_benchmarks import (
    _applied_risky_exposures,
    _applied_window_weights,
    _build_market_matrices,
    _PrecomputedMarketMatrices,
)
from app.domain._sv_oos import _ValidationAccelerationHooks, validate_strategy
from app.domain._sv_robustness import (
    _score_stage_a_from_common_start,
    apply_perturbed_param,
    evaluate_plateau_distribution,
)
from app.domain._sv_stats import (
    _curve_drawdown_ulcer_cagr,
    _primary_stat_from_returns,
    compute_hac_sharpe_segmented,
    derive_sub_seed,
    extract_dip_buy_episodes,
)
from app.domain._sv_types import (
    BESAG_CLIFFORD_STOP_K,
    BOOTSTRAP_MEAN_BLOCK,
    BOOTSTRAP_RESAMPLES,
    MIN_CIRCULAR_SHIFT_GAP,
    MIN_DIP_BUY_EPISODES,
    MIN_HAC_SESSIONS,
    NULL_MAX_DRAWS,
    PLATEAU_SMALL_N_MIN_RETENTION,
    PLATEAU_VARIANT_RETENTION_FLOOR,
    NullTestResult,
    PlateauVariantResult,
    PolitisRomanoCiResult,
    StrategyPlateauResult,
    StrategyValidationReport,
)
from app.domain.bars import Bar

STRATEGY_PROTOCOL_VERSION_V1_3 = sp.STRATEGY_PROTOCOL_VERSION_V1_3
ANNUALIZATION_FACTOR = math.sqrt(252.0)
_NULL_BATCH_SIZE = 32

# ---------------------------------------------------------------------------
# 1. Strictly Causal Vectorized NumPy Primitives (Zero-SciPy, 300x-590x vs stdlib)
# ---------------------------------------------------------------------------


def _numpy_causal_ema(x: np.ndarray, alpha: float, init_y: float) -> np.ndarray:
    """Exact bit-causal block-Toeplitz pure-NumPy IIR EMA (`max_diff < 1e-13` vs `lfilter`).

    Uses fixed 64-element row reductions (`np.sum(..., axis=2)`) with zero-padding so every
    prefix `out[:t+1]` is bit-for-bit invariant to future values or total sequence length.
    """
    n = int(x.size)
    if n == 0:
        return np.empty(0, dtype=np.float64)
    else:
        pass
    beta = 1.0 - alpha
    blk = 64
    pad = (-n) % blk
    xp = np.concatenate((x, np.zeros(pad, dtype=np.float64))) if pad > 0 else x
    nb = int(xp.size) // blk
    idx = np.arange(blk, dtype=np.int64)
    diff = idx[:, None] - idx[None, :]
    w_mat = np.where(diff >= 0, alpha * (beta ** np.maximum(diff, 0)), 0.0)
    b_pows = beta ** (idx + 1)
    b_blk = float(beta**blk)
    x_2d = xp.reshape(nb, blk)
    y_loc = np.sum(x_2d[:, None, :] * w_mat[None, :, :], axis=2)
    carries = np.empty(nb, dtype=np.float64)
    carry = float(init_y)
    for bi in range(nb):
        carries[bi] = carry
        carry = b_blk * carry + float(y_loc[bi, -1])
    return (y_loc + carries[:, None] * b_pows[None, :]).ravel()[:n]


def _numpy_rolling_max(x: np.ndarray, size: int) -> np.ndarray:
    """O(T) Van Herk/Gil-Werman pure-NumPy trailing rolling maximum (bit-exact)."""
    n = int(x.size)
    if n == 0 or size <= 1:
        return x.copy()
    elif size >= n:
        return np.maximum.accumulate(x)
    else:
        pass
    pad = (-n) % size
    padded = np.concatenate((x, np.full(pad, -np.inf, dtype=np.float64))) if pad > 0 else x
    blocks = padded.reshape(-1, size)
    pref = np.maximum.accumulate(blocks, axis=1).ravel()[:n]
    suff = np.maximum.accumulate(blocks[:, ::-1], axis=1)[:, ::-1].ravel()[:n]
    out = np.empty(n, dtype=np.float64)
    out[: size - 1] = pref[: size - 1]
    out[size - 1 :] = np.maximum(suff[: n - size + 1], pref[size - 1 :])
    return out


def _numpy_rolling_min(x: np.ndarray, size: int) -> np.ndarray:
    """O(T) Van Herk/Gil-Werman pure-NumPy trailing rolling minimum (bit-exact)."""
    return -_numpy_rolling_max(-x, size)


def _to_pos_float_arrays(
    prices: Sequence[float | None] | np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Convert price sequence to `(clean_f64, valid_bool, bad_prefix_sum)` in O(T)."""
    n = len(prices)
    if n == 0:
        empty_f = np.empty(0, dtype=np.float64)
        empty_b = np.empty(0, dtype=np.bool_)
        zero_i = np.zeros(1, dtype=np.int64)
        return empty_f, empty_b, zero_i
    else:
        pass
    if isinstance(prices, np.ndarray) and np.issubdtype(prices.dtype, np.floating):
        arr = prices.astype(np.float64, copy=False)
    else:
        arr = np.fromiter(
            (math.nan if v is None else float(v) for v in prices),
            dtype=np.float64,
            count=n,
        )
    valid = np.isfinite(arr) & (arr > 0.0)
    clean = np.where(valid, arr, 0.0)
    bad_cs = np.empty(n + 1, dtype=np.int64)
    bad_cs[0] = 0
    np.cumsum((~valid).astype(np.int64), out=bad_cs[1:])
    return clean, valid, bad_cs


_CMP_OPS = {
    "gt": operator.gt,
    "ge": operator.ge,
    "lt": operator.lt,
    "le": operator.le,
}


def _compare_array(lhs: np.ndarray, rhs: float, op: sp.CompareOp) -> np.ndarray:
    return _CMP_OPS[op](lhs, rhs)


def _bool_array_to_opt_tuple(vals: np.ndarray, valid: np.ndarray) -> tuple[bool | None, ...]:
    if vals.size == 0:
        return ()
    else:
        pass
    if bool(np.all(valid)):
        return tuple(vals.tolist())
    else:
        v_list = vals.tolist()
        m_list = valid.tolist()
        return tuple(v if m else None for v, m in zip(v_list, m_list, strict=True))


def _float_array_to_opt_tuple(vals: np.ndarray, valid: np.ndarray) -> tuple[float | None, ...]:
    if vals.size == 0:
        return ()
    else:
        pass
    if bool(np.all(valid)):
        return tuple(vals.tolist())
    else:
        v_list = vals.tolist()
        m_list = valid.tolist()
        return tuple(v if m else None for v, m in zip(v_list, m_list, strict=True))


def fast_eval_close_above_sma(
    prices: Sequence[float | None] | np.ndarray,
    window: int,
) -> tuple[bool | None, ...]:
    """Vectorized causal Primitive 1 (`P_t > SMA_window(t)`) via shifted prefix sum."""
    if window < 2:
        raise ValueError(f"close_above_sma window must be >= 2, got {window}")
    else:
        pass
    n = len(prices)
    if n < window:
        return tuple([None] * n)
    else:
        pass
    clean, valid, bad_cs = _to_pos_float_arrays(prices)
    # Shift by first valid value so prefix sum loses zero precision on large price levels.
    has_any = bool(np.any(valid))
    if not has_any:
        return tuple([None] * n)
    else:
        pass
    anchor = float(clean[int(np.argmax(valid))])
    shifted = np.where(valid, clean - anchor, 0.0)
    cs = np.empty(n + 1, dtype=np.float64)
    cs[0] = 0.0
    np.cumsum(shifted, out=cs[1:])

    ok_tail = (bad_cs[window:] - bad_cs[:-window]) == 0
    sma_tail = anchor + (cs[window:] - cs[:-window]) / float(window)
    cmp_tail = clean[window - 1 :] > sma_tail

    prefix_none: tuple[bool | None, ...] = (None,) * (window - 1)
    if bool(np.all(ok_tail)):
        return prefix_none + tuple(cmp_tail.tolist())
    else:
        return prefix_none + _bool_array_to_opt_tuple(cmp_tail, ok_tail)


def fast_eval_ema(
    prices: Sequence[float | None] | np.ndarray,
    span: int,
) -> tuple[float | None, ...]:
    """Vectorized causal EMA seeded with SMA of first contiguous `span` valid prices."""
    if span < 2:
        raise ValueError(f"ema span must be >= 2, got {span}")
    else:
        pass
    n = len(prices)
    if n < span:
        return tuple([None] * n)
    else:
        pass
    clean, valid, _ = _to_pos_float_arrays(prices)
    alpha = 2.0 / (span + 1.0)

    out = np.zeros(n, dtype=np.float64)
    out_ok = np.zeros(n, dtype=np.bool_)

    if bool(np.all(valid)):
        seed = float(np.mean(clean[:span]))
        out[span - 1] = seed
        out_ok[span - 1] = True
        if n > span:
            out[span:] = _numpy_causal_ema(clean[span:], alpha, seed)
            out_ok[span:] = True
        else:
            pass
        return _float_array_to_opt_tuple(out, out_ok)
    else:
        # Process each contiguous valid segment independently (resets cleanly on gaps).
        padded = np.empty(n + 2, dtype=np.int8)
        padded[0] = 0
        padded[1:-1] = valid.astype(np.int8)
        padded[-1] = 0
        diff = np.diff(padded)
        starts = np.flatnonzero(diff == 1)
        ends = np.flatnonzero(diff == -1)
        for s_i, e_i in zip(starts.tolist(), ends.tolist(), strict=True):
            seg_len = e_i - s_i
            if seg_len < span:
                continue
            else:
                pass
            seed_pos = s_i + span - 1
            seed = float(np.mean(clean[s_i : s_i + span]))
            out[seed_pos] = seed
            out_ok[seed_pos] = True
            if seg_len > span:
                out[s_i + span : e_i] = _numpy_causal_ema(clean[s_i + span : e_i], alpha, seed)
                out_ok[s_i + span : e_i] = True
            else:
                pass
        return _float_array_to_opt_tuple(out, out_ok)


def fast_eval_ema_cross(
    prices: Sequence[float | None] | np.ndarray,
    fast: int,
    slow: int,
) -> tuple[bool | None, ...]:
    """Vectorized causal Primitive 2 (`EMA_fast(t) > EMA_slow(t)`)."""
    if fast < 2 or slow <= fast:
        raise ValueError(f"ema_cross requires 2 <= fast < slow, got fast={fast}, slow={slow}")
    else:
        pass
    ema_f = fast_eval_ema(prices, fast)
    ema_s = fast_eval_ema(prices, slow)
    return tuple(
        None if (vf is None or vs is None) else (vf > vs)
        for vf, vs in zip(ema_f, ema_s, strict=True)
    )


def fast_eval_roc(
    prices: Sequence[float | None] | np.ndarray,
    window: int,
) -> tuple[float | None, ...]:
    """Vectorized causal rate-of-change `P_t / P_{t - window} - 1.0`."""
    if window < 1:
        raise ValueError(f"roc window must be >= 1, got {window}")
    else:
        pass
    n = len(prices)
    if n <= window:
        return tuple([None] * n)
    else:
        pass
    clean, valid, _ = _to_pos_float_arrays(prices)
    ok_tail = valid[window:] & valid[:-window]
    safe_prev = np.where(ok_tail, clean[:-window], 1.0)
    roc_tail = np.where(ok_tail, clean[window:] / safe_prev - 1.0, 0.0)
    ok_tail = ok_tail & np.isfinite(roc_tail)
    return (None,) * window + _float_array_to_opt_tuple(roc_tail, ok_tail)


def fast_eval_tsmom(
    prices: Sequence[float | None] | np.ndarray,
    lookback: int,
    skip_days: int = 0,
) -> tuple[bool | None, ...]:
    """Vectorized causal Primitive 3 (`P_{t - skip_days} > P_{t - lookback}`)."""
    if lookback < 2 or skip_days < 0 or skip_days >= lookback:
        raise ValueError(
            f"tsmom requires lookback >= 2 and 0 <= skip_days < lookback, "
            f"got lookback={lookback}, skip_days={skip_days}"
        )
    else:
        pass
    n = len(prices)
    if n <= lookback:
        return tuple([None] * n)
    else:
        pass
    clean, valid, _ = _to_pos_float_arrays(prices)
    end_idx_end = n - skip_days if skip_days > 0 else n
    p_end = clean[lookback - skip_days : end_idx_end]
    v_end = valid[lookback - skip_days : end_idx_end]
    p_start = clean[: n - lookback]
    v_start = valid[: n - lookback]
    ok_tail = v_end & v_start
    cmp_tail = p_end > p_start
    return (None,) * lookback + _bool_array_to_opt_tuple(cmp_tail, ok_tail)


def fast_eval_donchian_breakout(
    prices: Sequence[float | None] | np.ndarray,
    entry_n: int,
    exit_n: int,
) -> tuple[bool | None, ...]:
    """Vectorized causal Primitive 4: Donchian breakout latch on strictly prior `[t-n .. t-1]`."""
    if exit_n < 2 or entry_n < exit_n:
        raise ValueError(
            f"donchian_breakout requires 2 <= exit_n <= entry_n, "
            f"got entry_n={entry_n}, exit_n={exit_n}"
        )
    else:
        pass
    n = len(prices)
    if n <= entry_n:
        return tuple([None] * n)
    else:
        pass
    clean, valid, bad_cs = _to_pos_float_arrays(prices)
    # Strictly prior rolling max over [t-entry_n .. t-1] and min over [t-exit_n .. t-1].
    hi_all = _numpy_rolling_max(clean, entry_n)
    lo_all = _numpy_rolling_min(clean, exit_n)

    req_span = entry_n + 1
    ok_tail = (bad_cs[req_span:] - bad_cs[:-req_span]) == 0
    cur_tail = clean[entry_n:]
    hi_prior = hi_all[entry_n - 1 : n - 1]
    lo_prior = lo_all[entry_n - 1 : n - 1]

    up = cur_tail > hi_prior
    dn = cur_tail < lo_prior
    out: list[bool | None] = [None] * n
    state = False
    ok_list = ok_tail.tolist()
    up_list = up.tolist()
    dn_list = dn.tolist()
    for i in range(len(ok_list)):
        if not ok_list[i]:
            state = False
            out[entry_n + i] = None
        else:
            if up_list[i]:
                state = True
            elif dn_list[i]:
                state = False
            else:
                pass
            out[entry_n + i] = state
    return tuple(out)


def fast_eval_realized_vol(
    prices: Sequence[float | None] | np.ndarray,
    window: int,
) -> tuple[float | None, ...]:
    """Vectorized causal Primitive 5: annualized sample stdev (`ddof=1`) of log returns (%)."""
    if window < 2:
        raise ValueError(f"realized_vol window must be >= 2, got {window}")
    else:
        pass
    n = len(prices)
    if n <= window:
        return tuple([None] * n)
    else:
        pass
    clean, valid, bad_cs = _to_pos_float_arrays(prices)
    pair_ok = valid[1:] & valid[:-1]
    safe_cur = np.where(pair_ok, clean[1:], 1.0)
    safe_prv = np.where(pair_ok, clean[:-1], 1.0)
    lrs = np.where(pair_ok, np.log(safe_cur / safe_prv), 0.0)

    # Prefix sums of lrs & lrs^2 over lrs[0 .. n-2], where lrs[i] = log(P[i+1]/P[i]).
    s1 = np.empty(n, dtype=np.float64)
    s1[0] = 0.0
    np.cumsum(lrs, out=s1[1:])

    s2 = np.empty(n, dtype=np.float64)
    s2[0] = 0.0
    np.cumsum(lrs * lrs, out=s2[1:])

    req_span = window + 1
    ok_tail = (bad_cs[req_span:] - bad_cs[:-req_span]) == 0
    sum1 = s1[window:] - s1[:-window]
    sum2 = s2[window:] - s2[:-window]
    mean_lr = sum1 / float(window)
    # Unbiased variance (ddof=1): (sum(r^2) - window * mean^2) / (window - 1)
    ss = np.maximum(0.0, sum2 - float(window) * mean_lr * mean_lr)
    var = ss / float(window - 1)

    # Exact two-pass fallback ONLY on near-constant windows where cancellation could affect digits.
    cancel_mask = ok_tail & (var <= 1e-6 * (mean_lr * mean_lr + 1e-30))
    if bool(np.any(cancel_mask)):
        wins = sliding_window_view(lrs, window)
        for k in np.flatnonzero(cancel_mask).tolist():
            seg = wins[k]
            m_k = float(np.mean(seg))
            diff = seg - m_k
            var[k] = max(0.0, float(np.dot(diff, diff)) / float(window - 1))
    else:
        pass

    vols_tail = np.sqrt(var) * (ANNUALIZATION_FACTOR * 100.0)
    ok_tail = ok_tail & np.isfinite(vols_tail)
    return (None,) * window + _float_array_to_opt_tuple(vols_tail, ok_tail)


def fast_eval_realized_vol_signal(
    prices: Sequence[float | None] | np.ndarray,
    window: int,
    *,
    op: sp.CompareOp,
    threshold_pct: int | None = None,
    pct_lookback: int | None = None,
    pct_threshold: float | None = None,
    precomputed_vols: Sequence[float | None] | None = None,
) -> tuple[bool | None, ...]:
    """Vectorized causal Primitive 5 (boolean): fixed vol threshold OR rolling percentile."""
    vols = (
        precomputed_vols if precomputed_vols is not None else fast_eval_realized_vol(prices, window)
    )
    if threshold_pct is not None:
        n = len(vols)
        v_arr = np.fromiter(
            (math.nan if v is None else float(v) for v in vols),
            dtype=np.float64,
            count=n,
        )
        ok = np.isfinite(v_arr)
        cmp_arr = _compare_array(np.where(ok, v_arr, 0.0), float(threshold_pct), op)
        return _bool_array_to_opt_tuple(cmp_arr, ok)
    elif pct_lookback is not None and pct_threshold is not None:
        if pct_lookback < 2:
            raise ValueError(f"pct_lookback must be >= 2, got {pct_lookback}")
        else:
            pass
        return prim.eval_realized_vol_signal(
            prices if not isinstance(prices, np.ndarray) else prices.tolist(),
            window,
            op=op,
            pct_lookback=pct_lookback,
            pct_threshold=pct_threshold,
            precomputed_vols=vols,
        )
    else:
        raise ValueError(
            "realized_vol_signal requires threshold_pct OR (pct_lookback, pct_threshold)"
        )


def fast_eval_atr(
    bars: Sequence[Bar],
    dividends_by_date: Mapping[str, float],
    window: int,
) -> tuple[float | None, ...]:
    """Vectorized causal Primitive 6: Wilder-smoothed ATR on raw split-adjusted prices."""
    if window < 2:
        raise ValueError(f"atr window must be >= 2, got {window}")
    else:
        pass
    n = len(bars)
    if n <= window:
        return tuple([None] * n)
    else:
        pass

    highs = np.fromiter((b.high for b in bars), dtype=np.float64, count=n)
    lows = np.fromiter((b.low for b in bars), dtype=np.float64, count=n)
    opens = np.fromiter((b.open for b in bars), dtype=np.float64, count=n)
    closes = np.fromiter((b.close for b in bars), dtype=np.float64, count=n)
    if dividends_by_date:
        divs = np.fromiter(
            (float(dividends_by_date.get(b.date, 0.0)) for b in bars),
            dtype=np.float64,
            count=n,
        )
        bad_div = np.flatnonzero((~np.isfinite(divs)) | (divs < 0.0))
        if bad_div.size > 0:
            bi = int(bad_div[0])
            if bi >= 1:
                raise ValueError(f"invalid dividend for ATR on {bars[bi].date}")
            else:
                pass
        else:
            pass
    else:
        divs = np.zeros(n, dtype=np.float64)

    real_open = (
        np.isfinite(opens)
        & np.isfinite(highs)
        & np.isfinite(lows)
        & np.isfinite(closes)
        & (opens > 0.0)
        & (highs > 0.0)
        & (lows > 0.0)
        & (closes > 0.0)
        & (highs > lows)
        & (highs >= opens)
        & (highs >= closes)
        & (lows <= opens)
        & (lows <= closes)
    )
    prev_ok = np.isfinite(closes[:-1]) & (closes[:-1] > 0.0)
    step_ok = real_open[1:] & prev_ok

    adj_prev_c = closes[:-1] - divs[1:]
    bad_adj = np.flatnonzero(step_ok & (adj_prev_c <= 0.0))
    if bad_adj.size > 0:
        bi = int(bad_adj[0]) + 1
        raise ValueError(
            f"invalid_ex_div_prev_close: {bars[bi].date} "
            f"prev_close={closes[bi - 1]} <= div={divs[bi]}"
        )
    else:
        pass

    safe_adj = np.where(step_ok, adj_prev_c, 1.0)
    safe_hi = np.where(step_ok, highs[1:], 1.0)
    safe_lo = np.where(step_ok, lows[1:], 1.0)
    tr_vals = np.maximum(
        safe_hi - safe_lo,
        np.maximum(np.abs(safe_hi - safe_adj), np.abs(safe_lo - safe_adj)),
    )

    alpha = 1.0 / float(window)

    out = np.zeros(n, dtype=np.float64)
    out_ok = np.zeros(n, dtype=np.bool_)

    if bool(np.all(step_ok)):
        seed = float(np.mean(tr_vals[:window]))
        out[window] = seed
        out_ok[window] = True
        if n > window + 1:
            out[window + 1 :] = _numpy_causal_ema(tr_vals[window:], alpha, seed)
            out_ok[window + 1 :] = True
        else:
            pass
        return _float_array_to_opt_tuple(out, out_ok)
    else:
        padded = np.empty(step_ok.size + 2, dtype=np.int8)
        padded[0] = 0
        padded[1:-1] = step_ok.astype(np.int8)
        padded[-1] = 0
        diff = np.diff(padded)
        starts = np.flatnonzero(diff == 1)
        ends = np.flatnonzero(diff == -1)
        for s_i, e_i in zip(starts.tolist(), ends.tolist(), strict=True):
            seg_len = e_i - s_i
            if seg_len < window:
                continue
            else:
                pass
            seed = float(np.mean(tr_vals[s_i : s_i + window]))
            out[s_i + window] = seed
            out_ok[s_i + window] = True
            if seg_len > window:
                out[s_i + window + 1 : e_i + 1] = _numpy_causal_ema(
                    tr_vals[s_i + window : e_i], alpha, seed
                )
                out_ok[s_i + window + 1 : e_i + 1] = True
            else:
                pass
        return _float_array_to_opt_tuple(out, out_ok)


def fast_eval_atr_pct_signal(
    bars: Sequence[Bar],
    dividends_by_date: Mapping[str, float],
    window: int,
    *,
    op: sp.CompareOp,
    threshold_pct: int,
    precomputed_atrs: Sequence[float | None] | None = None,
) -> tuple[bool | None, ...]:
    """Vectorized causal Primitive 6 (boolean): `(ATR_t / C_t) * 100` threshold check."""
    atrs = (
        precomputed_atrs
        if precomputed_atrs is not None
        else fast_eval_atr(bars, dividends_by_date, window)
    )
    n = len(bars)
    if n == 0:
        return ()
    else:
        pass
    atr_arr = np.fromiter(
        (math.nan if v is None else float(v) for v in atrs),
        dtype=np.float64,
        count=n,
    )
    closes = np.fromiter((b.close for b in bars), dtype=np.float64, count=n)
    ok = np.isfinite(atr_arr) & np.isfinite(closes) & (closes > 0.0)
    safe_c = np.where(ok, closes, 1.0)
    atr_pct = np.where(ok, (atr_arr / safe_c) * 100.0, 0.0)
    cmp_arr = _compare_array(atr_pct, float(threshold_pct), op)
    return _bool_array_to_opt_tuple(cmp_arr, ok)


def fast_eval_drawdown_from_high(
    prices: Sequence[float | None] | np.ndarray,
    window: int,
) -> tuple[float | None, ...]:
    """Vectorized causal Primitive 7: rolling drawdown from `window`-session high (`<= 0`, %)."""
    if window < 2:
        raise ValueError(f"drawdown_from_high window must be >= 2, got {window}")
    else:
        pass
    n = len(prices)
    if n < window:
        return tuple([None] * n)
    else:
        pass
    clean, _, bad_cs = _to_pos_float_arrays(prices)
    ok_tail = (bad_cs[window:] - bad_cs[:-window]) == 0
    peaks = _numpy_rolling_max(clean, window)[window - 1 :]
    safe_peaks = np.where(ok_tail & (peaks > 0.0), peaks, 1.0)
    dd_tail = np.where(ok_tail, (clean[window - 1 :] - safe_peaks) / safe_peaks * 100.0, 0.0)
    ok_tail = ok_tail & np.isfinite(dd_tail)
    return (None,) * (window - 1) + _float_array_to_opt_tuple(dd_tail, ok_tail)


def fast_eval_drawdown_signal(
    prices: Sequence[float | None] | np.ndarray,
    window: int,
    *,
    op: sp.CompareOp,
    threshold_pct: int,
) -> tuple[bool | None, ...]:
    """Vectorized causal Primitive 7 (boolean)."""
    dds = fast_eval_drawdown_from_high(prices, window)
    n = len(dds)
    d_arr = np.fromiter(
        (math.nan if v is None else float(v) for v in dds),
        dtype=np.float64,
        count=n,
    )
    ok = np.isfinite(d_arr)
    cmp_arr = _compare_array(np.where(ok, d_arr, 0.0), float(threshold_pct), op)
    return _bool_array_to_opt_tuple(cmp_arr, ok)


def fast_eval_rel_strength(
    prices: Sequence[float | None] | np.ndarray,
    benchmark_prices: Sequence[float | None] | np.ndarray,
    window: int,
) -> tuple[float | None, ...]:
    """Vectorized causal Primitive 8: `ln(P_t/P_{t-n}) - ln(B_t/B_{t-n})`."""
    if window < 2:
        raise ValueError(f"rel_strength window must be >= 2, got {window}")
    else:
        pass
    n = len(prices)
    if n != len(benchmark_prices):
        raise ValueError(
            f"rel_strength length mismatch: asset={n} != benchmark={len(benchmark_prices)}"
        )
    else:
        pass
    if n <= window:
        return tuple([None] * n)
    else:
        pass
    p_clean, p_val, _ = _to_pos_float_arrays(prices)
    b_clean, b_val, _ = _to_pos_float_arrays(benchmark_prices)
    ok_tail = p_val[window:] & p_val[:-window] & b_val[window:] & b_val[:-window]
    sp_cur = np.where(ok_tail, p_clean[window:], 1.0)
    sp_old = np.where(ok_tail, p_clean[:-window], 1.0)
    sb_cur = np.where(ok_tail, b_clean[window:], 1.0)
    sb_old = np.where(ok_tail, b_clean[:-window], 1.0)
    scores = np.where(ok_tail, np.log(sp_cur / sp_old) - np.log(sb_cur / sb_old), 0.0)
    ok_tail = ok_tail & np.isfinite(scores)
    return (None,) * window + _float_array_to_opt_tuple(scores, ok_tail)


def fast_eval_rel_strength_signal(
    prices: Sequence[float | None] | np.ndarray,
    benchmark_prices: Sequence[float | None] | np.ndarray,
    window: int,
) -> tuple[bool | None, ...]:
    """Vectorized causal Primitive 8 (boolean): `rel_strength(t) > 0`."""
    scores = fast_eval_rel_strength(prices, benchmark_prices, window)
    return tuple(None if v is None else (v > 0.0) for v in scores)


def fast_evaluate_primitive_node(
    node: sp.PrimitiveNode,
    dates: Sequence[str],
    signal_closes_by_symbol: Mapping[str, Sequence[float | None] | np.ndarray],
    bars_by_symbol: Mapping[str, Sequence[Bar]],
    dividends_by_symbol: Mapping[str, Mapping[str, float]],
    event_timelines: Mapping[str, Mapping[str, str | None]],
    *,
    leg_symbol: str | None = None,
    aligned_macro_series: Mapping[str, Sequence[float | None]] | None = None,
    prim_cache: dict[tuple[object, ...], object] | None = None,
) -> tuple[bool | None, ...]:
    """Evaluate a validated `PrimitiveNode` using NumPy-accelerated v1.3 primitives."""
    if node.kind in {"event_ref", "series_level", "series_percentile"}:
        return prim.evaluate_primitive_node(
            node,
            dates,
            {},
            bars_by_symbol,
            dividends_by_symbol,
            event_timelines,
            leg_symbol=leg_symbol,
            aligned_macro_series=aligned_macro_series,
            prim_cache=prim_cache,
        )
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
            ck: tuple[object, ...] = ("fast_atr_sig", sym, w, op, thr_pct)
            if prim_cache is not None and ck in prim_cache:
                return prim_cache[ck]  # type: ignore[return-value]
            else:
                atr_ck: tuple[object, ...] = ("fast_atr_num", sym, w)
                if prim_cache is not None and atr_ck in prim_cache:
                    atrs: tuple[float | None, ...] = prim_cache[atr_ck]  # type: ignore[assignment]
                else:
                    atrs = fast_eval_atr(bars, dividends_by_symbol.get(sym, {}), w)
                    if prim_cache is not None:
                        prim_cache[atr_ck] = atrs
                    else:
                        pass
                res = fast_eval_atr_pct_signal(
                    bars,
                    dividends_by_symbol.get(sym, {}),
                    w,
                    op=op,
                    threshold_pct=thr_pct,
                    precomputed_atrs=atrs,
                )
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
        ck = ("fast_close_above_sma", sym, w)
        if prim_cache is not None and ck in prim_cache:
            return prim_cache[ck]  # type: ignore[return-value]
        else:
            res = fast_eval_close_above_sma(prices, w)
            if prim_cache is not None:
                prim_cache[ck] = res
            else:
                pass
            return res
    elif node.kind == "ema_cross":
        fast_w = int(node.fast or 2)
        slow_w = int(node.slow or 3)
        ck = ("fast_ema_cross", sym, fast_w, slow_w)
        if prim_cache is not None and ck in prim_cache:
            return prim_cache[ck]  # type: ignore[return-value]
        else:
            if fast_w < 2 or slow_w <= fast_w:
                raise ValueError(
                    f"ema_cross requires 2 <= fast < slow, got fast={fast_w}, slow={slow_w}"
                )
            else:
                pass
            ef_ck: tuple[object, ...] = ("fast_ema_num", sym, fast_w)
            es_ck: tuple[object, ...] = ("fast_ema_num", sym, slow_w)
            if prim_cache is not None and ef_ck in prim_cache:
                ema_f: tuple[float | None, ...] = prim_cache[ef_ck]  # type: ignore[assignment]
            else:
                ema_f = fast_eval_ema(prices, fast_w)
                if prim_cache is not None:
                    prim_cache[ef_ck] = ema_f
                else:
                    pass
            if prim_cache is not None and es_ck in prim_cache:
                ema_s: tuple[float | None, ...] = prim_cache[es_ck]  # type: ignore[assignment]
            else:
                ema_s = fast_eval_ema(prices, slow_w)
                if prim_cache is not None:
                    prim_cache[es_ck] = ema_s
                else:
                    pass
            res = tuple(
                None if (vf is None or vs is None) else (vf > vs)
                for vf, vs in zip(ema_f, ema_s, strict=True)
            )
            if prim_cache is not None:
                prim_cache[ck] = res
            else:
                pass
            return res
    elif node.kind == "tsmom":
        lb = int(node.lookback or 2)
        sk_d = int(node.skip_days or 0)
        ck = ("fast_tsmom", sym, lb, sk_d)
        if prim_cache is not None and ck in prim_cache:
            return prim_cache[ck]  # type: ignore[return-value]
        else:
            res = fast_eval_tsmom(prices, lb, sk_d)
            if prim_cache is not None:
                prim_cache[ck] = res
            else:
                pass
            return res
    elif node.kind == "donchian_breakout":
        en = int(node.entry_n or 2)
        ex = int(node.exit_n or 2)
        ck = ("fast_donchian_breakout", sym, en, ex)
        if prim_cache is not None and ck in prim_cache:
            return prim_cache[ck]  # type: ignore[return-value]
        else:
            res = fast_eval_donchian_breakout(prices, en, ex)
            if prim_cache is not None:
                prim_cache[ck] = res
            else:
                pass
            return res
    elif node.kind == "realized_vol":
        w = int(node.window or 2)
        op = node.op or "gt"
        ck = (
            "fast_realized_vol_sig",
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
            rv_ck: tuple[object, ...] = ("fast_realized_vol_num", sym, w)
            if prim_cache is not None and rv_ck in prim_cache:
                vols: tuple[float | None, ...] = prim_cache[rv_ck]  # type: ignore[assignment]
            else:
                vols = fast_eval_realized_vol(prices, w)
                if prim_cache is not None:
                    prim_cache[rv_ck] = vols
                else:
                    pass
            res = fast_eval_realized_vol_signal(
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
        ck = ("fast_drawdown_from_high", sym, w, op, thr_pct)
        if prim_cache is not None and ck in prim_cache:
            return prim_cache[ck]  # type: ignore[return-value]
        else:
            res = fast_eval_drawdown_signal(prices, w, op=op, threshold_pct=thr_pct)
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
            ck = ("fast_rel_strength_sig", sym, bench_sym, w)
            if prim_cache is not None and ck in prim_cache:
                return prim_cache[ck]  # type: ignore[return-value]
            else:
                res = fast_eval_rel_strength_signal(prices, bench_prices, w)
                if prim_cache is not None:
                    prim_cache[ck] = res
                else:
                    pass
                return res


def fast_evaluate_signal_tree(
    node: sp.SignalNode,
    dates: Sequence[str],
    signal_closes_by_symbol: Mapping[str, Sequence[float | None] | np.ndarray],
    bars_by_symbol: Mapping[str, Sequence[Bar]],
    dividends_by_symbol: Mapping[str, Mapping[str, float]],
    event_timelines: Mapping[str, Mapping[str, str | None]],
    *,
    leg_symbol: str | None = None,
    aligned_macro_series: Mapping[str, Sequence[float | None]] | None = None,
    prim_cache: dict[tuple[object, ...], object] | None = None,
) -> tuple[bool | None, ...]:
    """Evaluate a closed `SignalNode` tree using NumPy-accelerated v1.3 primitives."""
    if isinstance(node, sp.PrimitiveNode):
        return fast_evaluate_primitive_node(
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
            fast_evaluate_signal_tree(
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
        if n == 0:
            return ()
        else:
            pass
        k_children = len(child_series)
        c_valid = np.empty((k_children, n), dtype=np.bool_)
        c_vals = np.empty((k_children, n), dtype=np.bool_)
        for ci, seq in enumerate(child_series):
            c_valid[ci] = np.fromiter((v is not None for v in seq), dtype=np.bool_, count=n)
            c_vals[ci] = np.fromiter((bool(v) for v in seq), dtype=np.bool_, count=n)
        all_ok = np.all(c_valid, axis=0)
        if node.op == "not":
            res_b = ~c_vals[0]
        elif node.op == "and":
            res_b = np.all(c_vals, axis=0)
        elif node.op == "or":
            res_b = np.any(c_vals, axis=0)
        else:
            k_req = int(node.k or 1)
            res_b = np.sum(c_vals, axis=0) >= k_req
        return _bool_array_to_opt_tuple(res_b, all_ok)


# ---------------------------------------------------------------------------
# 2. Vectorized NumPy Batched Matched Nulls & Politis-Romano Bootstrap CI
# ---------------------------------------------------------------------------


def _finalize_stage_a_next_open(
    p_vals: np.ndarray,
    q_vals: np.ndarray,
    e_batch: np.ndarray,
    *,
    cash_yield: tr.CashYieldMode,
    c_on_arr: np.ndarray,
    e_pre: float,
    g_id_pre: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Combine pre-dot-producted `(p_vals, q_vals)` into `(r_mat, row_valid)` in-place."""
    bsz, t_len = p_vals.shape
    g_ids = p_vals
    g_ids += 1.0
    g_prev = np.empty((bsz, t_len), dtype=np.float64)
    g_prev[:, 0] = g_id_pre
    g_prev[:, 1:] = g_ids[:, :-1]

    pos_g = (g_ids > 0.0) & (g_prev > 0.0)
    safe_g_prev = np.where(pos_g, g_prev, 1.0)
    if cash_yield == "US3M":
        ep = np.empty((bsz, t_len), dtype=np.float64)
        ep[:, 0] = e_pre
        ep[:, 1:] = e_batch[:, :-1]
        cash_w = np.maximum(0.0, 1.0 - ep)
        np.multiply(cash_w, c_on_arr[np.newaxis, :], out=cash_w)
        q_vals += cash_w
    else:
        pass
    np.divide(q_vals, safe_g_prev, out=q_vals)
    q_vals += 1.0
    pos_on = q_vals > 0.0
    np.multiply(q_vals, g_ids, out=q_vals)
    q_vals -= 1.0
    row_valid = np.all(pos_g & pos_on & np.isfinite(q_vals), axis=1)
    return q_vals, row_valid


def _batch_stage_a_returns(
    w_batch: np.ndarray,
    e_batch: np.ndarray,
    *,
    fill_convention: tr.FillConvention,
    cash_yield: tr.CashYieldMode,
    rid_arr: np.ndarray,
    y_arr: np.ndarray,
    rcc_arr: np.ndarray,
    c_on_arr: np.ndarray,
    w_pre_arr: np.ndarray,
    e_pre: float,
    g_id_pre: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Batched NumPy Stage A kernel for `(B, T, N)` weight permutations without 3D copy."""
    bsz, t_len, n_syms = w_batch.shape
    if fill_convention == "next_open":
        p_vals = np.zeros((bsz, t_len), dtype=np.float64)
        q_vals = np.zeros((bsz, t_len), dtype=np.float64)
        q_vals[:, 0] = float(np.dot(w_pre_arr, y_arr[0]))
        for m in range(n_syms):
            wm = w_batch[:, :, m]
            p_vals += wm * rid_arr[:, m]
            q_vals[:, 1:] += wm[:, :-1] * y_arr[1:, m]
        return _finalize_stage_a_next_open(
            p_vals,
            q_vals,
            e_batch,
            cash_yield=cash_yield,
            c_on_arr=c_on_arr,
            e_pre=e_pre,
            g_id_pre=g_id_pre,
        )
    else:
        dots = np.zeros((bsz, t_len), dtype=np.float64)
        for m in range(n_syms):
            dots += w_batch[:, :, m] * rcc_arr[:, m]
        if cash_yield == "US3M":
            cash_w = np.maximum(0.0, 1.0 - e_batch)
            np.multiply(cash_w, c_on_arr[np.newaxis, :], out=cash_w)
            dots += cash_w
        else:
            pass
        row_valid = np.all(np.isfinite(dots) & ((1.0 + dots) > 0.0), axis=1)
        return dots, row_valid


def _batch_primary_stats(
    objective: sp.ObjectiveEnum,
    r_mat: np.ndarray,
    row_valid: np.ndarray,
    r_bench: np.ndarray,
    *,
    bench_mr: float | None,
    bench_cagr_pct: float | None,
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized primary statistic across `(B, T)` Stage A null return rows."""
    bsz, t_len = r_mat.shape
    stats = np.zeros(bsz, dtype=np.float64)
    valid = row_valid.copy()

    if objective == "risk_adjusted":
        if t_len < MIN_HAC_SESSIONS:
            return stats, np.zeros(bsz, dtype=np.bool_)
        else:
            pass
        d = r_mat - r_bench[np.newaxis, :]
        if not bool(np.all(valid)):
            d = np.where(valid[:, np.newaxis], d, 0.0)
        else:
            pass
        x_bar = np.mean(d, axis=1)
        d -= x_bar[:, np.newaxis]
        gamma_0 = np.einsum("bt,bt->b", d, d, optimize=False) / float(t_len)
        ok_g = valid & np.isfinite(x_bar) & np.isfinite(gamma_0) & (gamma_0 > 1e-18)
        safe_g0 = np.where(ok_g, gamma_0, 1.0)
        lag_l = int(math.floor(4.0 * ((t_len / 100.0) ** (2.0 / 9.0))))
        max_k = min(lag_l, t_len - 1)
        denom_w = float(lag_l + 1)
        eta_sum = np.zeros(bsz, dtype=np.float64)
        inv_t_g0 = 1.0 / (float(t_len) * safe_g0)
        for k in range(1, max_k + 1):
            w_k = 1.0 - float(k) / denom_w
            cov_k = np.einsum("bt,bt->b", d[:, k:], d[:, :-k], optimize=False)
            eta_sum += w_k * (cov_k * inv_t_g0)
        eta = 1.0 + 2.0 * eta_sum
        ok_eta = ok_g & np.isfinite(eta) & (eta > 1e-12)
        safe_denom = np.sqrt(np.where(ok_eta, safe_g0 * eta, 1.0))
        sr = ANNUALIZATION_FACTOR * x_bar / safe_denom
        valid = ok_eta & np.isfinite(sr)
        stats = np.where(valid, sr, 0.0)
        return stats, valid
    elif objective == "dip_buy":
        d = np.where(valid[:, np.newaxis], r_mat - r_bench[np.newaxis, :], 0.0)
        s = 252.0 * np.mean(d, axis=1)
        valid = valid & np.isfinite(s)
        return np.where(valid, s, 0.0), valid
    else:
        if bench_cagr_pct is None or bench_cagr_pct <= 0.0 or bench_mr is None:
            return stats, np.zeros(bsz, dtype=np.bool_)
        else:
            pass
        gross = np.where(valid[:, np.newaxis], 1.0 + r_mat, 1.0)
        valid = valid & np.all(np.isfinite(gross) & (gross > 0.0), axis=1)
        safe_gross = np.where(valid[:, np.newaxis], gross, 1.0)
        eq = np.cumprod(safe_gross, axis=1)
        peak = np.maximum.accumulate(np.maximum(1.0, eq), axis=1)
        dd_pct = (eq / peak - 1.0) * 100.0
        ulcer = np.sqrt(np.mean(dd_pct * dd_pct, axis=1))
        cagr_pct = (np.power(eq[:, -1], 252.0 / float(t_len)) - 1.0) * 100.0
        ok_u = valid & np.isfinite(ulcer) & (ulcer > 1e-12) & np.isfinite(cagr_pct)
        safe_u = np.where(ok_u, ulcer, 1.0)
        mr = cagr_pct / safe_u
        out_s = mr - bench_mr
        valid = ok_u & np.isfinite(out_s)
        return np.where(valid, out_s, 0.0), valid


def _score_exceedance_chunk(
    stats: np.ndarray,
    valid: np.ndarray,
    stat_obs: float,
    exc: int,
    draws: int,
    stop_k: int,
) -> tuple[int, int, bool]:
    """Scan chunk results strictly in draw order for exact Besag-Clifford `stop_k` stopping."""
    tol = 1e-12 * max(1.0, abs(stat_obs))
    thr = stat_obs - tol
    exceeds = (~valid) | (stats >= thr)
    if not bool(np.any(exceeds)):
        return exc, draws + int(exceeds.size), False
    else:
        pass
    for hit in exceeds.tolist():
        draws += 1
        if hit:
            exc += 1
            if exc >= stop_k:
                return exc, draws, True
            else:
                pass
        else:
            pass
    return exc, draws, False


def fast_run_matched_nulls(
    spec: sp.StrategySpec,
    mats: _PrecomputedMarketMatrices,
    *,
    start_idx: int,
    end_idx: int,
    r_a_bench_b: Sequence[float],
    stat_obs: float | None,
    perm_seed: str,
    window_id: str = "dev",
    max_draws: int = NULL_MAX_DRAWS,
    stop_k: int = BESAG_CLIFFORD_STOP_K,
) -> tuple[tuple[NullTestResult, ...], float | None]:
    """Vectorized `strategy-proto-v1.3` matched nulls using zero-3D-copy views + local PCG64."""
    w_rows, e_rows, w_pre, e_pre, g_id_pre = _applied_window_weights(mats, start_idx, end_idx)
    risky_e_rows = _applied_risky_exposures(mats, start_idx, end_idx)
    t_len = len(w_rows)
    n_syms = len(mats.symbols)

    w_arr = np.asarray(w_rows, dtype=np.float64).reshape((t_len, n_syms))
    e_arr = np.asarray(e_rows, dtype=np.float64)
    w_pre_arr = np.asarray(w_pre, dtype=np.float64)
    rid_arr = np.asarray(mats.rid[start_idx : end_idx + 1], dtype=np.float64).reshape(
        (t_len, n_syms)
    )
    y_arr = np.asarray(mats.y_mat[start_idx : end_idx + 1], dtype=np.float64).reshape(
        (t_len, n_syms)
    )
    rcc_arr = np.asarray(mats.r_cc[start_idx : end_idx + 1], dtype=np.float64).reshape(
        (t_len, n_syms)
    )
    c_on_arr = np.asarray(mats.c_on[start_idx : end_idx + 1], dtype=np.float64)
    r_bench_arr = np.asarray(r_a_bench_b, dtype=np.float64)

    bench_cagr_a: float | None = None
    bench_mr_a: float | None = None
    if spec.objective_enum == "drawdown":
        bench_cagr_a, _, _, bench_mr_a = _curve_drawdown_ulcer_cagr(r_a_bench_b)
    else:
        pass

    results: list[NullTestResult] = []

    # ---- Null 1: Circular Time-Shift (zero-3D-copy strided views) ----
    valid_shifts = np.arange(MIN_CIRCULAR_SHIFT_GAP, t_len - MIN_CIRCULAR_SHIFT_GAP + 1)
    if stat_obs is None or not math.isfinite(stat_obs):
        results.append(
            NullTestResult(
                null_id="circular_shift",
                applicable=True,
                status="degenerate_observed",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=min(int(valid_shifts.size), max_draws),
                early_stopped=False,
                sub_seed=None,
                note="valid and conservative (degenerate observed statistic)",
            )
        )
    elif valid_shifts.size == 0:
        results.append(
            NullTestResult(
                null_id="circular_shift",
                applicable=True,
                status="insufficient_dev",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=0,
                early_stopped=False,
                sub_seed=None,
                note="valid and conservative (T_W < 504, zero valid circular shifts)",
            )
        )
    else:
        seed_int, sub_hex = derive_sub_seed(perm_seed, "circular_shift", window_id)
        rng = np.random.Generator(np.random.PCG64(seed_int))
        b_max = min(int(valid_shifts.size), max_draws)
        chosen_shifts = rng.choice(valid_shifts, size=b_max, replace=False)

        w2 = np.ascontiguousarray(np.concatenate((w_arr, w_arr), axis=0))
        e2 = np.ascontiguousarray(np.concatenate((e_arr, e_arr)))
        rid_c = np.ascontiguousarray(rid_arr)
        y_c = np.ascontiguousarray(y_arr)
        rcc_c = np.ascontiguousarray(rcc_arr)
        q0_const = float(np.dot(w_pre_arr, y_c[0]))

        w_buf = np.empty((_NULL_BATCH_SIZE, t_len, n_syms), dtype=np.float64)
        e_buf = np.empty((_NULL_BATCH_SIZE, t_len), dtype=np.float64)
        exc = 0
        draws = 0
        stopped = False
        pos = 0
        while pos < b_max:
            end_b = min(b_max, pos + _NULL_BATCH_SIZE)
            shifts_b = chosen_shifts[pos:end_b]
            bsz = int(shifts_b.size)
            wb = w_buf[:bsz]
            eb = e_buf[:bsz]
            for bi, s in enumerate(shifts_b.tolist()):
                wb[bi] = w2[s : s + t_len]
                eb[bi] = e2[s : s + t_len]
            if mats.fill_convention == "next_open":
                p_vals = np.einsum("btm,tm->bt", wb, rid_c, optimize=False)
                q_vals = np.empty((bsz, t_len), dtype=np.float64)
                q_vals[:, 0] = q0_const
                np.einsum("btm,tm->bt", wb[:, :-1, :], y_c[1:], out=q_vals[:, 1:], optimize=False)
                r_mat, r_ok = _finalize_stage_a_next_open(
                    p_vals,
                    q_vals,
                    eb,
                    cash_yield=mats.cash_yield,
                    c_on_arr=c_on_arr,
                    e_pre=e_pre,
                    g_id_pre=g_id_pre,
                )
            else:
                r_mat = np.einsum("btm,tm->bt", wb, rcc_c, optimize=False)
                if mats.cash_yield == "US3M":
                    cash_w = np.maximum(0.0, 1.0 - eb)
                    np.multiply(cash_w, c_on_arr[np.newaxis, :], out=cash_w)
                    r_mat += cash_w
                else:
                    pass
                r_ok = np.all(np.isfinite(r_mat) & ((1.0 + r_mat) > 0.0), axis=1)

            stats_b, s_ok = _batch_primary_stats(
                spec.objective_enum,
                r_mat,
                r_ok,
                r_bench_arr,
                bench_mr=bench_mr_a,
                bench_cagr_pct=bench_cagr_a,
            )
            exc, draws, stopped = _score_exceedance_chunk(
                stats_b, s_ok, stat_obs, exc, draws, stop_k
            )
            if stopped:
                break
            else:
                pos = end_b

        p_val = (exc + 1.0) / (draws + 1.0)
        results.append(
            NullTestResult(
                null_id="circular_shift",
                applicable=True,
                status="evaluated",
                p_value=p_val,
                stat_obs=stat_obs,
                exceedances=exc,
                n_draws=draws,
                b_max=b_max,
                early_stopped=stopped,
                sub_seed=sub_hex,
                note=(
                    "valid and conservative (v1.3 PCG64 Besag-Clifford sequential stopping, "
                    "|s| >= 252)"
                ),
            )
        )

    # ---- Null 2: Spell-Shuffle (iff `spec.exposure_is_discrete_ladder`) ----
    if not spec.exposure_is_discrete_ladder:
        results.append(
            NullTestResult(
                null_id="spell_shuffle",
                applicable=False,
                status="not_applicable",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=0,
                early_stopped=False,
                sub_seed=None,
                note="not_applicable (requires N == 1 and single_asset discrete ladder)",
            )
        )
    elif stat_obs is None or not math.isfinite(stat_obs):
        results.append(
            NullTestResult(
                null_id="spell_shuffle",
                applicable=True,
                status="degenerate_observed",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=max_draws,
                early_stopped=False,
                sub_seed=None,
                note="valid and conservative (degenerate observed statistic)",
            )
        )
    else:
        spell_w: list[np.ndarray] = []
        spell_e: list[float] = []
        spell_l: list[int] = []
        cur_start = 0
        cur_risky_exp = risky_e_rows[0]
        for idx in range(1, t_len):
            if abs(risky_e_rows[idx] - cur_risky_exp) > 1e-12:
                spell_w.append(w_arr[cur_start])
                spell_e.append(float(e_arr[cur_start]))
                spell_l.append(idx - cur_start)
                cur_start = idx
                cur_risky_exp = risky_e_rows[idx]
            else:
                pass
        spell_w.append(w_arr[cur_start])
        spell_e.append(float(e_arr[cur_start]))
        spell_l.append(t_len - cur_start)

        sp_w_arr = np.asarray(spell_w, dtype=np.float64)
        sp_e_arr = np.asarray(spell_e, dtype=np.float64)
        sp_l_arr = np.asarray(spell_l, dtype=np.int64)
        n_spells = len(spell_l)

        seed_int, sub_hex = derive_sub_seed(perm_seed, "spell_shuffle", window_id)
        rng = np.random.Generator(np.random.PCG64(seed_int))
        exc = 0
        draws = 0
        stopped = False
        pos = 0
        while pos < max_draws:
            bsz = min(_NULL_BATCH_SIZE, max_draws - pos)
            w_batch = np.empty((bsz, t_len, n_syms), dtype=np.float64)
            e_batch = np.empty((bsz, t_len), dtype=np.float64)
            for bi in range(bsz):
                perm = rng.permutation(n_spells)
                lens_p = sp_l_arr[perm]
                w_batch[bi] = np.repeat(sp_w_arr[perm], lens_p, axis=0)
                e_batch[bi] = np.repeat(sp_e_arr[perm], lens_p)
            r_mat, r_ok = _batch_stage_a_returns(
                w_batch,
                e_batch,
                fill_convention=mats.fill_convention,
                cash_yield=mats.cash_yield,
                rid_arr=rid_arr,
                y_arr=y_arr,
                rcc_arr=rcc_arr,
                c_on_arr=c_on_arr,
                w_pre_arr=w_pre_arr,
                e_pre=e_pre,
                g_id_pre=g_id_pre,
            )
            stats_b, s_ok = _batch_primary_stats(
                spec.objective_enum,
                r_mat,
                r_ok,
                r_bench_arr,
                bench_mr=bench_mr_a,
                bench_cagr_pct=bench_cagr_a,
            )
            exc, draws, stopped = _score_exceedance_chunk(
                stats_b, s_ok, stat_obs, exc, draws, stop_k
            )
            if stopped:
                break
            else:
                pos += bsz

        p_val = (exc + 1.0) / (draws + 1.0)
        results.append(
            NullTestResult(
                null_id="spell_shuffle",
                applicable=True,
                status="evaluated",
                p_value=p_val,
                stat_obs=stat_obs,
                exceedances=exc,
                n_draws=draws,
                b_max=max_draws,
                early_stopped=stopped,
                sub_seed=sub_hex,
                note="valid and conservative (v1.3 PCG64 maximal (level, length) spell shuffle)",
            )
        )

    # ---- Null 3: `dip_buy` Deployment Relocation (Stars-and-Bars) ----
    if spec.objective_enum != "dip_buy":
        results.append(
            NullTestResult(
                null_id="deployment_relocation",
                applicable=False,
                status="not_applicable",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=0,
                early_stopped=False,
                sub_seed=None,
                note="not_applicable (objective_enum != 'dip_buy')",
            )
        )
    elif stat_obs is None or not math.isfinite(stat_obs):
        results.append(
            NullTestResult(
                null_id="deployment_relocation",
                applicable=True,
                status="degenerate_observed",
                p_value=None,
                stat_obs=stat_obs,
                exceedances=0,
                n_draws=0,
                b_max=max_draws,
                early_stopped=False,
                sub_seed=None,
                note="valid and conservative (degenerate observed statistic)",
            )
        )
    else:
        _, ep_spans = extract_dip_buy_episodes(risky_e_rows)
        k_eps = len(ep_spans)
        if k_eps < MIN_DIP_BUY_EPISODES:
            results.append(
                NullTestResult(
                    null_id="deployment_relocation",
                    applicable=True,
                    status="insufficient_dev",
                    p_value=None,
                    stat_obs=stat_obs,
                    exceedances=0,
                    n_draws=0,
                    b_max=max_draws,
                    early_stopped=False,
                    sub_seed=None,
                    note=(
                        f"insufficient_dev (dip_buy episodes K={k_eps} < {MIN_DIP_BUY_EPISODES})"
                    ),
                )
            )
        else:
            ep_w_blocks = [w_arr[s:e] for s, e in ep_spans]
            ep_e_blocks = [e_arr[s:e] for s, e in ep_spans]
            in_ep_mask = np.zeros(t_len, dtype=np.bool_)
            for s, e in ep_spans:
                in_ep_mask[s:e] = True
            base_w = w_arr[~in_ep_mask]
            base_e = e_arr[~in_ep_mask]
            m_base = int(base_w.shape[0])
            free_slots = m_base - (k_eps - 1)
            universe_size = free_slots + k_eps

            seed_int, sub_hex = derive_sub_seed(perm_seed, "deployment_relocation", window_id)
            rng = np.random.Generator(np.random.PCG64(seed_int))
            exc = 0
            draws = 0
            stopped = False
            pos = 0
            while pos < max_draws:
                bsz = min(_NULL_BATCH_SIZE, max_draws - pos)
                w_batch = np.empty((bsz, t_len, n_syms), dtype=np.float64)
                e_batch = np.empty((bsz, t_len), dtype=np.float64)
                for bi in range(bsz):
                    ep_order = rng.permutation(k_eps)
                    bars_chosen = np.sort(rng.choice(universe_size, size=k_eps, replace=False))
                    b_cursor = 0
                    out_cursor = 0
                    prev_bar = -1
                    for j in range(k_eps):
                        cur_bar = int(bars_chosen[j])
                        g_free = cur_bar - prev_bar - 1
                        gap = g_free if j == 0 else g_free + 1
                        if gap > 0:
                            w_batch[bi, out_cursor : out_cursor + gap] = base_w[
                                b_cursor : b_cursor + gap
                            ]
                            e_batch[bi, out_cursor : out_cursor + gap] = base_e[
                                b_cursor : b_cursor + gap
                            ]
                            b_cursor += gap
                            out_cursor += gap
                        else:
                            pass
                        ep_id = int(ep_order[j])
                        ep_len = int(ep_e_blocks[ep_id].size)
                        w_batch[bi, out_cursor : out_cursor + ep_len] = ep_w_blocks[ep_id]
                        e_batch[bi, out_cursor : out_cursor + ep_len] = ep_e_blocks[ep_id]
                        out_cursor += ep_len
                        prev_bar = cur_bar
                    tail_gap = (universe_size - 1) - prev_bar
                    if tail_gap > 0:
                        w_batch[bi, out_cursor : out_cursor + tail_gap] = base_w[
                            b_cursor : b_cursor + tail_gap
                        ]
                        e_batch[bi, out_cursor : out_cursor + tail_gap] = base_e[
                            b_cursor : b_cursor + tail_gap
                        ]
                    else:
                        pass
                r_mat, r_ok = _batch_stage_a_returns(
                    w_batch,
                    e_batch,
                    fill_convention=mats.fill_convention,
                    cash_yield=mats.cash_yield,
                    rid_arr=rid_arr,
                    y_arr=y_arr,
                    rcc_arr=rcc_arr,
                    c_on_arr=c_on_arr,
                    w_pre_arr=w_pre_arr,
                    e_pre=e_pre,
                    g_id_pre=g_id_pre,
                )
                stats_b, s_ok = _batch_primary_stats(
                    spec.objective_enum,
                    r_mat,
                    r_ok,
                    r_bench_arr,
                    bench_mr=bench_mr_a,
                    bench_cagr_pct=bench_cagr_a,
                )
                exc, draws, stopped = _score_exceedance_chunk(
                    stats_b, s_ok, stat_obs, exc, draws, stop_k
                )
                if stopped:
                    break
                else:
                    pos += bsz

            p_val = (exc + 1.0) / (draws + 1.0)
            results.append(
                NullTestResult(
                    null_id="deployment_relocation",
                    applicable=True,
                    status="evaluated",
                    p_value=p_val,
                    stat_obs=stat_obs,
                    exceedances=exc,
                    n_draws=draws,
                    b_max=max_draws,
                    early_stopped=stopped,
                    sub_seed=sub_hex,
                    note="valid and conservative (v1.3 PCG64 Stars-and-Bars relocation)",
                )
            )

    applicable = [r for r in results if r.applicable]
    if not applicable or any(r.p_value is None for r in applicable):
        p_family: float | None = None
    else:
        p_family = max(float(r.p_value) for r in applicable if r.p_value is not None)
    return tuple(results), p_family


def fast_politis_romano_ci(
    active_returns: Sequence[float],
    *,
    perm_seed: str,
    window_id: str = "dev",
    mean_block_length: float = BOOTSTRAP_MEAN_BLOCK,
    n_boot: int = BOOTSTRAP_RESAMPLES,
) -> PolitisRomanoCiResult:
    """Vectorized NumPy Politis-Romano stationary block bootstrap 95% CI with local PCG64."""
    t_len = len(active_returns)
    if t_len == 0 or n_boot <= 0:
        return PolitisRomanoCiResult(
            mean_ann_pp=None,
            ci_low_pp=None,
            ci_high_pp=None,
            mean_block_length=mean_block_length,
            n_boot=n_boot,
            n_obs=t_len,
            excludes_zero=False,
        )
    else:
        pass
    arr = np.asarray(active_returns, dtype=np.float64)
    if not bool(np.all(np.isfinite(arr))):
        return PolitisRomanoCiResult(
            mean_ann_pp=None,
            ci_low_pp=None,
            ci_high_pp=None,
            mean_block_length=mean_block_length,
            n_boot=n_boot,
            n_obs=t_len,
            excludes_zero=False,
        )
    else:
        pass
    mean_ann_pp = float(np.mean(arr)) * 252.0 * 100.0
    doubled = np.concatenate((arr, arr))
    prefix = np.empty(2 * t_len + 1, dtype=np.float64)
    prefix[0] = 0.0
    np.cumsum(doubled, out=prefix[1:])

    seed_int, _ = derive_sub_seed(perm_seed, "politis_romano_ci", window_id)
    rng = np.random.Generator(np.random.PCG64(seed_int))
    p_geo = 1.0 / max(1.0, float(mean_block_length))
    est_blocks = max(16, int(math.ceil(float(t_len) * p_geo * 2.5)) + 32)
    scale = (252.0 * 100.0) / float(t_len)

    starts = rng.integers(0, t_len, size=(n_boot, est_blocks))
    lengths = np.minimum(t_len, rng.geometric(p_geo, size=(n_boot, est_blocks)))
    cum = np.cumsum(lengths, axis=1)
    while bool(np.any(cum[:, -1] < t_len)):
        extra = max(8, int(math.ceil(float(t_len) * p_geo)) + 16)
        starts = np.concatenate((starts, rng.integers(0, t_len, size=(n_boot, extra))), axis=1)
        ext_l = np.minimum(t_len, rng.geometric(p_geo, size=(n_boot, extra)))
        lengths = np.concatenate((lengths, ext_l), axis=1)
        cum = np.cumsum(lengths, axis=1)

    prev_cum = cum - lengths
    eff_len = np.clip(t_len - prev_cum, 0, lengths)
    block_sums = prefix[starts + eff_len] - prefix[starts]
    boot_vals = np.sort(np.sum(block_sums, axis=1) * scale)

    lo_idx = max(0, min(n_boot - 1, int(math.floor(0.025 * (n_boot - 1)))))
    hi_idx = max(0, min(n_boot - 1, int(math.ceil(0.975 * (n_boot - 1)))))
    ci_lo = float(boot_vals[lo_idx])
    ci_hi = float(boot_vals[hi_idx])
    return PolitisRomanoCiResult(
        mean_ann_pp=mean_ann_pp,
        ci_low_pp=ci_lo,
        ci_high_pp=ci_hi,
        mean_block_length=mean_block_length,
        n_boot=n_boot,
        n_obs=t_len,
        excludes_zero=(ci_lo > 0.0 or ci_hi < 0.0),
    )


# ---------------------------------------------------------------------------
# 3. Vectorized NumPy Ledoit-Wolf Constant-Corr Cov & Fast Stage-A Plateau
# ---------------------------------------------------------------------------


def _fast_build_log_returns(closes: Sequence[float]) -> np.ndarray:
    """Precompute `(T,)` float64 log-return vector once per symbol for zero-copy cov slicing."""
    arr = np.asarray(closes, dtype=np.float64)
    out = np.zeros(arr.size, dtype=np.float64)
    if arr.size > 1:
        out[1:] = np.log(arr[1:] / arr[:-1])
    else:
        pass
    return out


def _fast_ledoit_wolf_const_corr_cov(
    log_returns_by_sym: Mapping[str, Sequence[float]],
) -> dict[tuple[str, str], float]:
    """NumPy vectorized Ledoit-Wolf (2004b) constant-correlation shrinkage daily covariance."""
    syms = tuple(log_returns_by_sym.keys())
    n_assets = len(syms)
    if n_assets == 0:
        raise ValueError("invalid_cov_input: requires >= 1 asset")
    else:
        pass
    first = log_returns_by_sym[syms[0]]
    t_len = len(first)
    if t_len < 2:
        raise ValueError("invalid_cov_input: requires >= 2 observations")
    else:
        pass
    if isinstance(first, np.ndarray):
        mat = np.column_stack([log_returns_by_sym[s] for s in syms])
    else:
        mat = np.asarray([log_returns_by_sym[s] for s in syms], dtype=np.float64).T
    if not bool(np.all(np.isfinite(mat))):
        raise ValueError("invalid_cov_input: non-finite log returns")
    else:
        pass
    if n_assets == 1:
        x0 = mat[:, 0] - float(np.mean(mat[:, 0]))
        v0 = float(np.dot(x0, x0)) / float(t_len)
        return {(syms[0], syms[0]): v0}
    else:
        pass

    x_mat = mat - np.mean(mat, axis=0, keepdims=True)
    s_mat = (x_mat.T @ x_mat) / float(t_len)
    s_mat = 0.5 * (s_mat + s_mat.T)
    diag_all = np.diag(s_mat)
    active_idx = np.flatnonzero(diag_all > 1e-18)
    m = int(active_idx.size)
    if m == 0:
        return {(si, sj): 0.0 for si in syms for sj in syms}
    elif m == 1:
        i0 = int(active_idx[0])
        out = {(si, sj): 0.0 for si in syms for sj in syms}
        out[(syms[i0], syms[i0])] = float(diag_all[i0])
        return out
    else:
        pass

    x_act = x_mat[:, active_idx]
    s_act = s_mat[np.ix_(active_idx, active_idx)]
    diag_s = np.diag(s_act)
    stds = np.sqrt(diag_s)
    outer_stds = np.outer(stds, stds)
    corr_act = s_act / outer_stds
    r_bar = float(np.sum(corr_act) - float(m)) / float(m * (m - 1))
    target_mat = r_bar * outer_stds
    np.fill_diagonal(target_mat, diag_s)

    y_sq = x_act * x_act
    pi_mat = (y_sq.T @ y_sq) / float(t_len) - s_act * s_act
    pi_hat = float(np.sum(pi_mat))

    theta_mat = ((x_act * y_sq).T @ x_act) / float(t_len) - diag_s[:, np.newaxis] * s_act
    ratio_mat = np.outer(1.0 / stds, stds)
    rho_off = ratio_mat * theta_mat + ratio_mat.T * theta_mat.T
    np.fill_diagonal(rho_off, 0.0)
    rho_hat = float(np.sum(np.diag(pi_mat))) + 0.5 * r_bar * float(np.sum(rho_off))

    diff = target_mat - s_act
    gamma_hat = float(np.sum(diff * diff))
    if gamma_hat <= 1e-24:
        delta = 0.0
    else:
        kappa = (pi_hat - rho_hat) / gamma_hat
        delta = max(0.0, min(1.0, kappa / float(t_len)))

    shrunk = (1.0 - delta) * s_act + delta * target_mat
    np.fill_diagonal(shrunk, diag_s)
    shrunk = 0.5 * (shrunk + shrunk.T)

    out_cov: dict[tuple[str, str], float] = {(si, sj): 0.0 for si in syms for sj in syms}
    act_list = active_idx.tolist()
    for ai, orig_i in enumerate(act_list):
        si = syms[orig_i]
        out_cov[(si, si)] = float(shrunk[ai, ai])
        for aj in range(ai + 1, m):
            sj = syms[act_list[aj]]
            v_ij = float(shrunk[ai, aj])
            out_cov[(si, sj)] = v_ij
            out_cov[(sj, si)] = v_ij
    return out_cov


_V13_ENGINE_HOOKS = eng._EngineAccelerationHooks(
    eval_signal_tree=fast_evaluate_signal_tree,
    eval_primitive_node=fast_evaluate_primitive_node,
    eval_rel_strength=fast_eval_rel_strength,
    eval_realized_vol=fast_eval_realized_vol,
    eval_atr=fast_eval_atr,
    eval_cov=_fast_ledoit_wolf_const_corr_cov,
    build_log_returns=_fast_build_log_returns,
    protocol_version=STRATEGY_PROTOCOL_VERSION_V1_3,
)


@dataclass(frozen=True)
class _FastPlateauVariantTrace:
    dates: tuple[str, ...]
    r_stage_a: tuple[float, ...]
    target_rows: tuple[tuple[float, ...], ...]


def _fast_stage_a_plateau_trace(
    spec: sp.StrategySpec,
    prepared: eng._PreparedEngineInputs,
    *,
    date_to_mkt_idx: Mapping[str, int],
    r_on_rows: tuple[tuple[float, ...], ...],
    r_id_rows: tuple[tuple[float, ...], ...],
    r_cc_rows: tuple[tuple[float, ...], ...],
    c_on_vec: tuple[float, ...],
) -> _FastPlateauVariantTrace:
    """Lean exact Stage-A-only FSM loop for plateau neighbors (zero accounting/decision bloat)."""
    acct_ctx = prepared.acct_ctx
    eval_dates = acct_ctx.dates
    symbols = spec.universe.symbols
    def_sym = spec.execution.defensive_asset
    acct_symbols = (*symbols, def_sym) if def_sym is not None else symbols
    n_acct = len(acct_symbols)
    n_risky = len(symbols)
    is_next_open = spec.execution.fill_convention == "next_open"
    is_us3m = spec.execution.cash_yield == "US3M"
    is_v2_plus = spec.schema_version in {
        sp.STRATEGY_SCHEMA_VERSION_V2,
        sp.STRATEGY_SCHEMA_VERSION_V3,
    }
    has_stops = spec.stops.mode != "none"
    use_band = spec.execution.rebalance_band > 0.0

    hyst_fsm = eng.HysteresisFSM(spec.hysteresis.persist_days, spec.hysteresis.min_hold_days)
    tracker = eng._StopTracker(
        mode=spec.stops.mode,
        cooldown_days=spec.hysteresis.cooldown_days,
        k_atr=spec.stops.k_atr,
        dd_threshold_frac=(
            spec.stops.dd_threshold_pct / 100.0 if spec.stops.dd_threshold_pct is not None else None
        ),
        leg_hwm={sym: None for sym in symbols},
        leg_stop_level={sym: None for sym in symbols},
        leg_cooldown_until={sym: None for sym in symbols},
    )

    w_close = [0.0] * n_acct
    prev_acct_vec = [0.0] * n_acct
    prev_targets: dict[str, float] = {sym: 0.0 for sym in symbols}
    prev_hold_drifted = False
    equity_a = 1.0

    r_stage_a_out: list[float] = []
    target_rows_out: list[tuple[float, ...]] = []
    bars_aligned = prepared.bars_aligned
    divs_effective = prepared.divs_effective
    stop_atr_by_sym = prepared.stop_atr_by_sym
    sizing_vol_by_sym = prepared.sizing_vol_by_sym
    sizing_atr_by_sym = prepared.sizing_atr_by_sym
    log_returns_by_sym = prepared.log_returns_by_sym

    for k, cur_d in enumerate(eval_dates):
        g_idx = prepared.t0 + k
        if k == 0:
            r_a = 0.0
        else:
            mi = date_to_mkt_idx[cur_d]
            cash_prev = max(0.0, 1.0 - sum(w_close))
            c_on = c_on_vec[mi] if is_us3m else 0.0
            if is_next_open:
                r_on = r_on_rows[mi]
                r_id = r_id_rows[mi]
                risky_on = 0.0
                for i in range(n_acct):
                    risky_on += w_close[i] * r_on[i]
                g_on = 1.0 + risky_on + cash_prev * c_on
                if not math.isfinite(g_on) or g_on <= 0.0:
                    raise ValueError(f"non-positive overnight gross factor on {cur_d}")
                else:
                    pass
                if prev_hold_drifted:
                    w_eff = [(w_close[i] * (1.0 + r_on[i])) / g_on for i in range(n_acct)]
                else:
                    w_eff = prev_acct_vec
                risky_id = 0.0
                for i in range(n_acct):
                    risky_id += w_eff[i] * r_id[i]
                g_id = 1.0 + risky_id
                if not math.isfinite(g_id) or g_id <= 0.0:
                    raise ValueError(f"non-positive intraday gross factor on {cur_d}")
                else:
                    pass
                w_close = [(w_eff[i] * (1.0 + r_id[i])) / g_id for i in range(n_acct)]
                r_a = g_on * g_id - 1.0
            else:
                r_cc = r_cc_rows[mi]
                risky_cc = 0.0
                for i in range(n_acct):
                    risky_cc += w_close[i] * r_cc[i]
                g_cc = 1.0 + risky_cc + cash_prev * c_on
                if not math.isfinite(g_cc) or g_cc <= 0.0:
                    raise ValueError(f"non-positive close-to-close gross factor on {cur_d}")
                else:
                    pass
                if prev_hold_drifted:
                    w_close = [(w_close[i] * (1.0 + r_cc[i])) / g_cc for i in range(n_acct)]
                else:
                    w_close = list(prev_acct_vec)
                r_a = g_cc - 1.0
            equity_a *= 1.0 + r_a
        r_stage_a_out.append(r_a)

        cand_exp = prepared.regime_candidates[k]
        sleeve_exp_pre_mask, _ = hyst_fsm.step(k, cand_exp)
        scheduled = eng.is_scheduled_rebalance(k, eval_dates, spec.execution.rebalance_cadence)

        if has_stops:
            cur_bars = {sym: bars_aligned[sym][g_idx] for sym in symbols}
            cur_divs = {sym: divs_effective[sym].get(cur_d, 0.0) for sym in symbols}
            cur_stop_atrs = {
                sym: stop_atr_by_sym[sym][g_idx] if sym in stop_atr_by_sym else None
                for sym in symbols
            }
            stopped_today_legs, sleeve_stopped_today = eng._update_stops_before_signals(
                tracker,
                k=k,
                cur_d=cur_d,
                symbols=symbols,
                prev_targets=prev_targets,
                cur_equity_a=equity_a,
                cur_bars=cur_bars,
                cur_divs=cur_divs,
                cur_atrs=cur_stop_atrs,
            )
        else:
            cur_bars = None
            cur_stop_atrs = None
            stopped_today_legs = set()
            sleeve_stopped_today = False

        if scheduled:
            prev_active = frozenset(sym for sym in symbols if prev_targets[sym] > 0.0)
            active_legs, _, _, _ = eng._select_active_legs(
                spec, prepared, g_idx, prev_active=prev_active
            )
            cur_lr_windows: dict[str, Sequence[float]] | None = None
            cov_key: tuple[object, ...] | None = None
            if spec.sizing.mode == "cov_vol_target" and spec.sizing.vol_window is not None:
                vw = spec.sizing.vol_window
                if prepared.cov_cache is not None:
                    cov_key = (active_legs, g_idx, vw)
                else:
                    pass
                if prepared.cov_cache is None or cov_key not in prepared.cov_cache:
                    cur_lr_windows = {
                        sym: log_returns_by_sym[sym][g_idx - vw + 1 : g_idx + 1]
                        for sym in active_legs
                    }
                else:
                    cur_lr_windows = {}
            else:
                pass
            if cur_bars is None:
                cur_bars = {sym: bars_aligned[sym][g_idx] for sym in symbols}
            else:
                pass
            cur_vols = {
                sym: sizing_vol_by_sym[sym][g_idx] if sym in sizing_vol_by_sym else None
                for sym in symbols
            }
            cur_sz_atrs = {
                sym: sizing_atr_by_sym[sym][g_idx] if sym in sizing_atr_by_sym else None
                for sym in symbols
            }
            sized_w, _ = eng._compute_sized_weights(
                spec,
                sleeve_exposure=sleeve_exp_pre_mask,
                active_legs=active_legs,
                cur_bars=cur_bars,
                cur_vols=cur_vols,
                cur_sizing_atrs=cur_sz_atrs,
                cur_log_return_windows=cur_lr_windows,
                cov_cache=prepared.cov_cache,
                cov_cache_key=cov_key,
                cov_fn=_fast_ledoit_wolf_const_corr_cov,
            )
            if has_stops:
                masked_w, _, _ = eng._apply_stop_mask(tracker, spec, k=k, weights=sized_w)
            else:
                masked_w = sized_w
            band_held = False
            if k > 0 and use_band and not stopped_today_legs and not sleeve_stopped_today:
                cur_ref_w = (
                    {symbols[i]: w_close[i] for i in range(n_risky)} if is_v2_plus else prev_targets
                )
                active_masked = {s for s, w in masked_w.items() if w > 0.0}
                active_ref = {s for s in symbols if cur_ref_w[s] > 0.0}
                if active_masked == active_ref and active_masked:
                    l1_delta = math.fsum(abs(masked_w[s] - cur_ref_w[s]) for s in symbols)
                    if l1_delta < spec.execution.rebalance_band:
                        final_w = prev_targets
                        band_held = True
                    else:
                        final_w = masked_w
                else:
                    final_w = masked_w
            else:
                final_w = masked_w
            cur_hold_drifted = is_v2_plus and band_held
            if has_stops:
                assert cur_stop_atrs is not None
                eng._emit_episode_and_reference_stops(
                    tracker,
                    spec,
                    k=k,
                    cur_d=cur_d,
                    final_weights=final_w,
                    prev_targets=prev_targets,
                    cur_equity_a=equity_a,
                    cur_bars=cur_bars,
                    cur_stop_atrs=cur_stop_atrs,
                )
            else:
                pass
        else:
            if has_stops:
                assert cur_bars is not None and cur_stop_atrs is not None
                final_w, leg_masked, sleeve_masked, _ = eng._apply_stop_mask_and_emit_episode(
                    tracker,
                    spec,
                    k=k,
                    cur_d=cur_d,
                    weights=dict(prev_targets),
                    prev_targets=prev_targets,
                    cur_equity_a=equity_a,
                    cur_bars=cur_bars,
                    cur_stop_atrs=cur_stop_atrs,
                )
                any_held_stopped = (
                    bool(stopped_today_legs)
                    or sleeve_stopped_today
                    or (sleeve_masked and any(w_close[i] > 0.0 for i in range(n_risky)))
                    or any(w_close[i] > 0.0 for i, s in enumerate(symbols) if s in leg_masked)
                )
                cur_hold_drifted = is_v2_plus and not any_held_stopped
            else:
                final_w = prev_targets
                cur_hold_drifted = is_v2_plus

        if final_w is not prev_targets:
            acct_vec = [float(final_w[sym]) for sym in symbols]
            if def_sym is not None:
                w_def = max(0.0, 1.0 - math.fsum(acct_vec))
                acct_vec.append(w_def)
                while math.fsum(acct_vec) > 1.0 or sum(acct_vec) > 1.0:
                    if w_def <= 0.0:
                        break
                    else:
                        pass
                    step = max(max(math.fsum(acct_vec), sum(acct_vec)) - 1.0, math.ulp(1.0))
                    w_def = max(0.0, w_def - step)
                    acct_vec[-1] = w_def
            else:
                pass
            prev_targets = dict(final_w)
            prev_acct_vec = acct_vec
        else:
            pass
        target_rows_out.append(tuple(prev_acct_vec))
        prev_hold_drifted = cur_hold_drifted

    return _FastPlateauVariantTrace(
        dates=eval_dates,
        r_stage_a=tuple(r_stage_a_out),
        target_rows=tuple(target_rows_out),
    )


def _fast_score_variant_from_common_start(
    spec: sp.StrategySpec,
    trace: _FastPlateauVariantTrace,
    common_start_date: str,
    *,
    date_to_mkt_idx: Mapping[str, int],
    rid_arr: np.ndarray,
    y_arr: np.ndarray,
    rcc_arr: np.ndarray,
    c_on_arr: np.ndarray,
) -> float | None:
    """Vectorized exact Stage-A plateau variant score from `common_start_date`."""
    dates = trace.dates
    n_days = len(dates)
    if n_days < 3:
        return None
    else:
        pass
    start_idx: int | None = None
    for idx in range(2, n_days):
        if dates[idx] >= common_start_date:
            start_idx = idx
            break
        else:
            pass
    if start_idx is None:
        return None
    else:
        pass
    end_idx = n_days - 1
    is_next_open = spec.execution.fill_convention == "next_open"
    shift = 1 if is_next_open else 2
    w_rows = [trace.target_rows[k - shift] for k in range(start_idx, end_idx + 1)]
    n_p = len(w_rows)
    w_mat = np.asarray(w_rows, dtype=np.float64)
    w_bar = np.mean(w_mat, axis=0)
    e_bar = float(np.sum(w_bar))

    m_indices = np.asarray([date_to_mkt_idx[dates[k]] for k in range(start_idx, end_idx + 1)])
    if is_next_open:
        p_vec = rid_arr[m_indices] @ w_bar
        q_vec = y_arr[m_indices] @ w_bar
        p_prev_idx = date_to_mkt_idx[dates[start_idx - 1]]
        g_id_0 = 1.0 + float(rid_arr[p_prev_idx] @ w_bar)
        g_ids = 1.0 + p_vec
        g_prev = np.empty(n_p, dtype=np.float64)
        g_prev[0] = g_id_0
        g_prev[1:] = g_ids[:-1]
        if bool(np.any(g_ids <= 0.0)) or bool(np.any(g_prev <= 0.0)):
            return None
        else:
            pass
        if spec.execution.cash_yield == "US3M":
            cash_w = max(0.0, 1.0 - e_bar)
            g_on = 1.0 + (q_vec + cash_w * c_on_arr[m_indices]) / g_prev
        else:
            g_on = 1.0 + q_vec / g_prev
        if bool(np.any(g_on <= 0.0)):
            return None
        else:
            pass
        r_a_b_arr = g_on * g_ids - 1.0
    else:
        r_a_b_arr = rcc_arr[m_indices] @ w_bar
        if spec.execution.cash_yield == "US3M":
            r_a_b_arr = r_a_b_arr + max(0.0, 1.0 - e_bar) * c_on_arr[m_indices]
        else:
            pass
    if not bool(np.all(np.isfinite(r_a_b_arr))):
        return None
    else:
        pass
    r_a_s = trace.r_stage_a[start_idx : end_idx + 1]
    return _primary_stat_from_returns(spec.objective_enum, r_a_s, r_a_b_arr.tolist())


def fast_run_strategy_backtest(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    *,
    as_of: str | None = None,
    prep_cache: eng.BundlePrepCache | None = None,
) -> eng.StrategyBacktestResult:
    """Execute fail-closed `strategy-proto-v1.3` backtest with NumPy primitives & covariance."""
    return eng.run_strategy_backtest(
        spec,
        bundle,
        as_of=as_of,
        prep_cache=prep_cache,
        _hooks=_V13_ENGINE_HOOKS,
    )


def fast_evaluate_strategy_plateau(
    spec: sp.StrategySpec,
    dev_bundle: eng.MarketDataBundle,
    *,
    dev_end_date: str,
    base_stat: float | None,
    base_backtest: eng.StrategyBacktestResult | None = None,
    base_mats: _PrecomputedMarketMatrices | None = None,
    prep_cache: eng.BundlePrepCache | None = None,
) -> StrategyPlateauResult:
    """Common-window distribution-level `±20%` parameter plateau under `strategy-proto-v1.3`."""
    params = sp.perturbable_params(spec)
    if not params:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="无数值可扰动参数",
        )
    else:
        pass
    if base_stat is None or not math.isfinite(base_stat) or base_stat <= 0.0:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="基准主指标非正或退化，跳过参数高原检验",
        )
    else:
        pass

    local_cache = (
        prep_cache
        if (prep_cache is not None and prep_cache.bundle is dev_bundle)
        else eng.BundlePrepCache(dev_bundle)
    )
    already_bounded = (
        all(
            not bars or bars[-1].date <= dev_end_date for bars in dev_bundle.bars_by_symbol.values()
        )
        and all(
            all(d <= dev_end_date for d in dmap) for dmap in dev_bundle.dividends_by_symbol.values()
        )
        and all(
            cov is None or cov.synced_to <= dev_end_date
            for cov in dev_bundle.coverage_by_symbol.values()
        )
        and all(d <= dev_end_date for d, _ in dev_bundle.us3m_fixings)
        and all(
            all(d <= dev_end_date for d in tmap) for tmap in dev_bundle.event_timelines.values()
        )
        and all(
            all(obs_d <= dev_end_date for obs_d, _ in pts)
            for pts in dev_bundle.macro_series.values()
        )
    )
    eff_as_of: str | None = None if already_bounded else dev_end_date
    active_bundle, active_cache = local_cache.for_as_of(eff_as_of)

    eff_base_bt = (
        base_backtest
        if base_backtest is not None
        else fast_run_strategy_backtest(spec, active_bundle, prep_cache=active_cache)
    )
    eff_base_mats = (
        base_mats
        if base_mats is not None
        else _build_market_matrices(spec, active_bundle, eff_base_bt)
    )
    if len(eff_base_mats.dates) < 3:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="基准公共窗口交易日不足",
        )
    else:
        pass

    # Precompute market return arrays ONCE over the full common-date calendar of `active_bundle`
    # (covering any variant whose warmup `t0` starts earlier than `eff_base_bt`!).
    risky_syms = spec.universe.symbols
    def_sym = spec.execution.defensive_asset
    acct_syms = (*risky_syms, def_sym) if def_sym is not None else risky_syms
    base_prep, _ = eng._prepare_engine_inputs(
        spec, active_bundle, prep_cache=active_cache, _hooks=_V13_ENGINE_HOOKS
    )
    if base_prep is None:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="基准公共窗口数据不可用",
        )
    else:
        pass

    full_dates = base_prep.dates
    n_full = len(full_dates)
    n_acct = len(acct_syms)
    date_to_mkt_idx = {d: i for i, d in enumerate(full_dates)}
    bars_map_full = base_prep.bars_map
    divs_full = base_prep.divs_effective
    is_next_open = spec.execution.fill_convention == "next_open"
    is_us3m = spec.execution.cash_yield == "US3M"

    # Vectorized OHLCV return precomputation over `full_dates` (replaces nested Python loops).
    opens_mat = np.empty((n_full, n_acct), dtype=np.float64)
    closes_mat = np.empty((n_full, n_acct), dtype=np.float64)
    divs_mat = np.zeros((n_full, n_acct), dtype=np.float64)
    for col_i, sym in enumerate(acct_syms):
        b_sym = bars_map_full[sym]
        opens_mat[:, col_i] = np.fromiter(
            (b_sym[d_str].open for d_str in full_dates), dtype=np.float64, count=n_full
        )
        closes_mat[:, col_i] = np.fromiter(
            (b_sym[d_str].close for d_str in full_dates), dtype=np.float64, count=n_full
        )
        d_map = divs_full[sym]
        if d_map:
            divs_mat[:, col_i] = np.fromiter(
                (float(d_map.get(d_str, 0.0)) for d_str in full_dates),
                dtype=np.float64,
                count=n_full,
            )
        else:
            pass

    r_on_arr = np.zeros((n_full, n_acct), dtype=np.float64)
    rid_arr = np.zeros((n_full, n_acct), dtype=np.float64)
    y_arr = np.zeros((n_full, n_acct), dtype=np.float64)
    rcc_arr = np.zeros((n_full, n_acct), dtype=np.float64)
    if is_next_open:
        rid_arr = closes_mat / opens_mat - 1.0
        if n_full > 1:
            r_on_arr[1:, :] = (opens_mat[1:, :] + divs_mat[1:, :]) / closes_mat[:-1, :] - 1.0
            y_arr[1:, :] = (1.0 + rid_arr[:-1, :]) * r_on_arr[1:, :]
        else:
            pass
    elif n_full > 1:
        rcc_arr[1:, :] = (closes_mat[1:, :] + divs_mat[1:, :]) / closes_mat[:-1, :] - 1.0
    else:
        pass

    c_on_list: list[float] = [0.0]
    if is_us3m:
        acc_map = base_prep.acct_ctx.us3m_accruals
        fix_dates = base_prep.acct_ctx.fix_dates
        fix_rates = base_prep.acct_ctx.fix_rates
        max_stale = base_prep.acct_ctx.max_stale_calendar_days
        for idx in range(1, n_full):
            prev_d = full_dates[idx - 1]
            d_str = full_dates[idx]
            c_acc = acc_map.get((prev_d, d_str))
            if c_acc is not None:
                c_on_list.append(c_acc)
            else:
                c_on_list.append(
                    tr._accrue_from_indexed_fixings(prev_d, d_str, fix_dates, fix_rates, max_stale)
                )
    else:
        c_on_list.extend([0.0] * max(0, n_full - 1))

    r_on_rows = tuple(map(tuple, r_on_arr.tolist()))
    r_id_rows = tuple(map(tuple, rid_arr.tolist()))
    r_cc_rows = tuple(map(tuple, rcc_arr.tolist()))
    c_on_vec = tuple(c_on_list)
    c_on_arr = np.asarray(c_on_vec, dtype=np.float64)

    pending: list[
        tuple[
            sp.PerturbableParam,
            Literal["minus_20", "plus_20"],
            int | float,
            sp.StrategySpec | None,
            _FastPlateauVariantTrace | None,
        ]
    ] = []
    seen_hashes: set[str] = {spec.spec_hash()}
    common_start_date = eff_base_mats.dates[2]

    for param in params:
        candidates: tuple[tuple[Literal["minus_20", "plus_20"], int | float], ...] = (
            ("minus_20", param.minus_20_value),
            ("plus_20", param.plus_20_value),
        )
        for direction, new_val in candidates:
            if new_val == param.base_value:
                continue
            else:
                pass
            try:
                raw_pert = apply_perturbed_param(spec, param.path, new_val)
                pert_payload = {
                    **sp.semantic_spec_dict(raw_pert),
                    "name": spec.name,
                    "description": spec.description,
                    "category": spec.category,
                }
                pert_spec = sp.parse_strategy_spec(pert_payload)
                pert_hash = pert_spec.spec_hash()
                if pert_hash in seen_hashes:
                    continue
                else:
                    seen_hashes.add(pert_hash)
                pert_prep, missing_codes = eng._prepare_engine_inputs(
                    pert_spec,
                    active_bundle,
                    prep_cache=active_cache,
                    _hooks=_V13_ENGINE_HOOKS,
                )
                if pert_prep is None:
                    raise ValueError(f"strategy_backtest_failed: {', '.join(missing_codes)}")
                else:
                    pass
                trace = _fast_stage_a_plateau_trace(
                    pert_spec,
                    pert_prep,
                    date_to_mkt_idx=date_to_mkt_idx,
                    r_on_rows=r_on_rows,
                    r_id_rows=r_id_rows,
                    r_cc_rows=r_cc_rows,
                    c_on_vec=c_on_vec,
                )
                if len(trace.dates) >= 3 and trace.dates[2] > common_start_date:
                    common_start_date = trace.dates[2]
                else:
                    pass
                pending.append((param, direction, new_val, pert_spec, trace))
            except (ValueError, sp.StrategySpecError):
                pending.append((param, direction, new_val, None, None))

    if not pending:
        return StrategyPlateauResult(
            status="not_applicable",
            base_stat=base_stat,
            min_retention_ratio=None,
            variants=(),
            reason="所有 ±20% 扰动在边界截断后与原参数重合",
            common_start_date=common_start_date,
        )
    else:
        pass

    base_stat_common = _score_stage_a_from_common_start(
        spec, eff_base_bt, eff_base_mats, common_start_date
    )
    if base_stat_common is None or not math.isfinite(base_stat_common) or base_stat_common <= 0.0:
        fail_variants = tuple(
            PlateauVariantResult(
                param_path=param.path,
                direction=direction,
                base_value=param.base_value,
                perturbed_value=new_val,
                stat_stage_a=None,
                retention_ratio=None,
                passed=False,
            )
            for param, direction, new_val, _, _ in pending
        )
        return StrategyPlateauResult(
            status="fail",
            base_stat=base_stat_common,
            min_retention_ratio=None,
            variants=fail_variants,
            reason="公共计分窗口基准主指标非正或退化",
            median_retention=None,
            pass_fraction_40=0.0,
            worst_retention=None,
            common_start_date=common_start_date,
        )
    else:
        pass

    per_var_floor = (
        PLATEAU_SMALL_N_MIN_RETENTION if len(pending) <= 2 else PLATEAU_VARIANT_RETENTION_FLOOR
    )
    variants: list[PlateauVariantResult] = []
    ratios: list[float | None] = []
    for param, direction, new_val, pert_spec, trace in pending:
        if pert_spec is None or trace is None:
            s_var: float | None = None
        else:
            s_var = _fast_score_variant_from_common_start(
                pert_spec,
                trace,
                common_start_date,
                date_to_mkt_idx=date_to_mkt_idx,
                rid_arr=rid_arr,
                y_arr=y_arr,
                rcc_arr=rcc_arr,
                c_on_arr=c_on_arr,
            )
        if s_var is None or not math.isfinite(s_var):
            ratio: float | None = None
            v_pass = False
        else:
            ratio = s_var / base_stat_common
            v_pass = ratio >= per_var_floor - 1e-12
        ratios.append(ratio)
        variants.append(
            PlateauVariantResult(
                param_path=param.path,
                direction=direction,
                base_value=param.base_value,
                perturbed_value=new_val,
                stat_stage_a=s_var,
                retention_ratio=ratio,
                passed=v_pass,
            )
        )

    dist_pass, median_ret, pass_frac_40, worst_ret, fail_reason = evaluate_plateau_distribution(
        ratios
    )
    return StrategyPlateauResult(
        status="pass" if dist_pass else "fail",
        base_stat=base_stat_common,
        min_retention_ratio=worst_ret,
        variants=tuple(variants),
        reason=fail_reason,
        median_retention=median_ret,
        pass_fraction_40=pass_frac_40,
        worst_retention=worst_ret,
        common_start_date=common_start_date,
    )


_V13_VALIDATION_HOOKS = _ValidationAccelerationHooks(
    protocol_version=STRATEGY_PROTOCOL_VERSION_V1_3,
    run_backtest=fast_run_strategy_backtest,
    run_matched_nulls=fast_run_matched_nulls,
    politis_romano_ci=fast_politis_romano_ci,
    evaluate_plateau=fast_evaluate_strategy_plateau,
)


@dataclass(frozen=True)
class FastDevScreenMetrics:
    """Lean Stage-1 Dev screening metrics computed directly via NumPy (`strategy-proto-v1.3`)."""

    protocol_version: str
    engine_version: str
    spec_hash: str
    data_fingerprint: str
    dev_start: str
    dev_end: str
    n_sessions_dev: int
    objective_enum: str
    dev_sharpe_b: float | None
    dev_max_dd_pct: float | None
    bench_b_max_dd_pct: float | None
    delta_mdd_pp: float | None
    dev_ulcer_pct: float | None
    bench_b_ulcer_pct: float | None
    delta_ulcer_pp: float | None
    dev_cagr_b_pct: float | None
    bench_b_cagr_pct: float | None
    cagr_giveup_pp: float | None
    dev_active_ratio: float | None
    dev_annualized_turnover: float | None
    breakeven_pass: bool | None
    stage_b_returns: tuple[float, ...] = ()
    valid: bool = True
    missing_reason: str | None = None


def fast_bundle_binary_fingerprint(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    *,
    as_of: str | None = None,
) -> str:
    """Fast deterministic binary SHA-256 fingerprint over referenced market arrays (~100x faster
    than recursive canonical JSON hashing for high-throughput Stage-1/batch screening)."""
    h = hashlib.sha256()
    h.update(b"tb-fast-fp/v1.3|")
    h.update(spec.spec_hash().encode("ascii"))
    h.update(b"|")
    h.update((as_of or "").encode("ascii"))
    syms = sorted(set(sp.referenced_symbols(spec)))
    for sym in syms:
        bars = bundle.bars_by_symbol.get(sym, ())
        if as_of is not None:
            bars = [b for b in bars if b.date <= as_of]
        else:
            pass
        h.update(f"|B:{sym}:{len(bars)}".encode("ascii"))
        if bars:
            h.update(bars[0].date.encode("ascii"))
            h.update(bars[-1].date.encode("ascii"))
            arr = np.empty((len(bars), 4), dtype=np.float64)
            arr[:, 0] = np.fromiter((b.open for b in bars), dtype=np.float64, count=len(bars))
            arr[:, 1] = np.fromiter((b.high for b in bars), dtype=np.float64, count=len(bars))
            arr[:, 2] = np.fromiter((b.low for b in bars), dtype=np.float64, count=len(bars))
            arr[:, 3] = np.fromiter((b.close for b in bars), dtype=np.float64, count=len(bars))
            h.update(arr.tobytes())
        else:
            pass
        dmap = bundle.dividends_by_symbol.get(sym, {})
        if dmap:
            items = sorted((k, float(v)) for k, v in dmap.items() if as_of is None or k <= as_of)
            h.update(f"|D:{len(items)}".encode("ascii"))
            for dk, dv in items:
                h.update(f"{dk}={dv:.8f};".encode("ascii"))
        else:
            pass
    if spec.execution.cash_yield == "US3M":
        us3m = [(d, float(v)) for d, v in bundle.us3m_fixings if as_of is None or d <= as_of]
        h.update(f"|US3M:{len(us3m)}".encode("ascii"))
        if us3m:
            h.update(us3m[0][0].encode("ascii"))
            h.update(us3m[-1][0].encode("ascii"))
            u_arr = np.fromiter((v for _, v in us3m), dtype=np.float64, count=len(us3m))
            h.update(u_arr.tobytes())
        else:
            pass
    else:
        pass
    for mkey in sorted(sp.referenced_macro_series(spec)):
        pts = [
            (d, float(v))
            for d, v in bundle.macro_series.get(mkey, ())
            if as_of is None or d <= as_of
        ]
        h.update(f"|M:{mkey}:{len(pts)}".encode("ascii"))
        if pts:
            h.update(pts[0][0].encode("ascii"))
            h.update(pts[-1][0].encode("ascii"))
            m_arr = np.fromiter((v for _, v in pts), dtype=np.float64, count=len(pts))
            h.update(m_arr.tobytes())
        else:
            pass
    return h.hexdigest()


def fast_screen_strategy_dev(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    *,
    as_of: str | None = None,
    prep_cache: eng.BundlePrepCache | None = None,
    include_returns: bool = False,
) -> FastDevScreenMetrics:
    """Lean Stage-1 Dev screening via `strategy-proto-v1.3` (skips decisions/WF/LOCO/nulls).

    Computes exact Stage-B net returns (with `base_cost_bps` friction) and warm-started
    exposure-matched Benchmark B Stage-B returns in ~15-40ms for >25k cand/hr throughput.
    """
    dev_cutoff = verify_core.FINAL_OOS_START
    eff_as_of = as_of
    local_cache = (
        prep_cache
        if (prep_cache is not None and prep_cache.bundle is bundle)
        else eng.BundlePrepCache(bundle)
    )
    active_bundle, active_cache = local_cache.for_as_of(eff_as_of)
    prepared, missing_codes = eng._prepare_engine_inputs(
        spec, active_bundle, prep_cache=active_cache, _hooks=_V13_ENGINE_HOOKS
    )
    if prepared is None:
        raise ValueError(f"strategy_backtest_failed: {', '.join(missing_codes)}")
    else:
        pass

    risky_syms = spec.universe.symbols
    def_sym = spec.execution.defensive_asset
    acct_syms = (*risky_syms, def_sym) if def_sym is not None else risky_syms
    full_dates = prepared.dates
    n_full = len(full_dates)
    n_acct = len(acct_syms)
    date_to_mkt_idx = {d: i for i, d in enumerate(full_dates)}
    bars_map_full = prepared.bars_map
    divs_full = prepared.divs_effective
    is_next_open = spec.execution.fill_convention == "next_open"
    is_us3m = spec.execution.cash_yield == "US3M"

    opens_mat = np.empty((n_full, n_acct), dtype=np.float64)
    closes_mat = np.empty((n_full, n_acct), dtype=np.float64)
    divs_mat = np.zeros((n_full, n_acct), dtype=np.float64)
    for col_i, sym in enumerate(acct_syms):
        b_sym = bars_map_full[sym]
        opens_mat[:, col_i] = np.fromiter(
            (b_sym[d_str].open for d_str in full_dates), dtype=np.float64, count=n_full
        )
        closes_mat[:, col_i] = np.fromiter(
            (b_sym[d_str].close for d_str in full_dates), dtype=np.float64, count=n_full
        )
        d_map = divs_full[sym]
        if d_map:
            divs_mat[:, col_i] = np.fromiter(
                (float(d_map.get(d_str, 0.0)) for d_str in full_dates),
                dtype=np.float64,
                count=n_full,
            )
        else:
            pass

    r_on_arr = np.zeros((n_full, n_acct), dtype=np.float64)
    rid_arr = np.zeros((n_full, n_acct), dtype=np.float64)
    y_arr = np.zeros((n_full, n_acct), dtype=np.float64)
    rcc_arr = np.zeros((n_full, n_acct), dtype=np.float64)
    if is_next_open:
        rid_arr = closes_mat / opens_mat - 1.0
        if n_full > 1:
            r_on_arr[1:, :] = (opens_mat[1:, :] + divs_mat[1:, :]) / closes_mat[:-1, :] - 1.0
            y_arr[1:, :] = (1.0 + rid_arr[:-1, :]) * r_on_arr[1:, :]
        else:
            pass
    elif n_full > 1:
        rcc_arr[1:, :] = (closes_mat[1:, :] + divs_mat[1:, :]) / closes_mat[:-1, :] - 1.0
    else:
        pass

    c_on_list: list[float] = [0.0]
    if is_us3m:
        acc_map = prepared.acct_ctx.us3m_accruals
        fix_dates = prepared.acct_ctx.fix_dates
        fix_rates = prepared.acct_ctx.fix_rates
        max_stale = prepared.acct_ctx.max_stale_calendar_days
        for idx in range(1, n_full):
            prev_d = full_dates[idx - 1]
            d_str = full_dates[idx]
            c_acc = acc_map.get((prev_d, d_str))
            if c_acc is not None:
                c_on_list.append(c_acc)
            else:
                c_on_list.append(
                    tr._accrue_from_indexed_fixings(prev_d, d_str, fix_dates, fix_rates, max_stale)
                )
    else:
        c_on_list.extend([0.0] * max(0, n_full - 1))

    r_on_rows = tuple(map(tuple, r_on_arr.tolist()))
    r_id_rows = tuple(map(tuple, rid_arr.tolist()))
    r_cc_rows = tuple(map(tuple, rcc_arr.tolist()))
    c_on_vec = tuple(c_on_list)
    c_on_arr = np.asarray(c_on_vec, dtype=np.float64)

    trace = _fast_stage_a_plateau_trace(
        spec,
        prepared,
        date_to_mkt_idx=date_to_mkt_idx,
        r_on_rows=r_on_rows,
        r_id_rows=r_id_rows,
        r_cc_rows=r_cc_rows,
        c_on_vec=c_on_vec,
    )
    eval_dates = trace.dates
    # Physically isolate Dev (< FINAL_OOS_START) with protocol embargo purge.
    dev_indices = [i for i, ds in enumerate(eval_dates) if ds < dev_cutoff]
    if len(dev_indices) < 3:
        raise ValueError("insufficient_dev_sessions: fewer than 3 Dev sessions")
    else:
        pass
    embargo = sp.effective_embargo_sessions_for_protocol(spec, STRATEGY_PROTOCOL_VERSION_V1_3)
    dev_end_idx = dev_indices[-1]
    if any(ds >= dev_cutoff for ds in eval_dates) and dev_end_idx - embargo >= 2:
        dev_end_idx = dev_end_idx - embargo
    else:
        pass
    start_idx = 2
    if dev_end_idx < start_idx:
        raise ValueError("insufficient_dev_sessions: fewer than 1 scored Dev session")
    else:
        pass

    n_dev = dev_end_idx - start_idx + 1
    shift = 1 if is_next_open else 2
    w_mat = np.asarray(
        [trace.target_rows[k - shift] for k in range(start_idx, dev_end_idx + 1)],
        dtype=np.float64,
    )
    w_bar = np.mean(w_mat, axis=0)
    e_bar = float(np.sum(w_bar[: len(risky_syms)]))

    # Compute strategy Stage-B net returns (`r_stage_a - turnover * base_cost_rate`).
    r_a_arr = np.asarray(trace.r_stage_a[start_idx : dev_end_idx + 1], dtype=np.float64)
    w_prev_mat = np.empty_like(w_mat)
    if start_idx - shift - 1 >= 0:
        w_prev_mat[0, :] = trace.target_rows[start_idx - shift - 1]
    else:
        w_prev_mat[0, :] = 0.0
    if n_dev > 1:
        w_prev_mat[1:, :] = w_mat[:-1, :]
    else:
        pass
    turn_arr = np.sum(np.abs(w_mat - w_prev_mat), axis=1)
    cost_rate = (
        float(
            spec.execution.commission_bps
            + 0.5 * spec.execution.spread_bps
            + spec.execution.slippage_bps
        )
        / 10_000.0
    )
    r_b_strat = (1.0 + r_a_arr) * (1.0 - turn_arr * cost_rate) - 1.0
    r_2x_strat = (1.0 + r_a_arr) * (1.0 - turn_arr * (2.0 * cost_rate)) - 1.0
    ann_turn = float(np.sum(turn_arr)) * (252.0 / float(n_dev))

    # Vectorized warm-started exposure-matched Benchmark B Stage-A & Stage-B returns.
    m_indices = np.asarray(
        [date_to_mkt_idx[eval_dates[k]] for k in range(start_idx, dev_end_idx + 1)],
        dtype=np.intp,
    )
    if is_next_open:
        p_vec = rid_arr[m_indices] @ w_bar
        q_vec = y_arr[m_indices] @ w_bar
        p_prev_idx = date_to_mkt_idx[eval_dates[start_idx - 1]]
        g_id_0 = 1.0 + float(rid_arr[p_prev_idx] @ w_bar)
        g_ids = 1.0 + p_vec
        g_prev = np.empty(n_dev, dtype=np.float64)
        g_prev[0] = g_id_0
        g_prev[1:] = g_ids[:-1]
        if bool(np.any(g_ids <= 0.0)) or bool(np.any(g_prev <= 0.0)):
            raise ValueError("benchmark_non_positive_equity")
        else:
            pass
        if is_us3m:
            cash_w = max(0.0, 1.0 - float(np.sum(w_bar)))
            g_on = 1.0 + (q_vec + cash_w * c_on_arr[m_indices]) / g_prev
        else:
            g_on = 1.0 + q_vec / g_prev
        r_b_bench = g_on * g_ids - 1.0
    else:
        r_b_bench = rcc_arr[m_indices] @ w_bar
        if is_us3m:
            r_b_bench = r_b_bench + max(0.0, 1.0 - float(np.sum(w_bar))) * c_on_arr[m_indices]
        else:
            pass

    strat_list = r_b_strat.tolist()
    bench_list = r_b_bench.tolist()
    active_list = (r_b_strat - r_b_bench).tolist()
    dev_sharpe_b = compute_hac_sharpe_segmented([active_list])
    cagr_s, ulcer_s, mdd_s, _ = _curve_drawdown_ulcer_cagr(strat_list)
    cagr_b, ulcer_b, mdd_b, _ = _curve_drawdown_ulcer_cagr(bench_list)
    cagr_2x, ulcer_2x, _, _ = _curve_drawdown_ulcer_cagr(r_2x_strat.tolist())

    delta_mdd = (
        round((mdd_b - mdd_s) * 100.0, 4) if (mdd_b is not None and mdd_s is not None) else None
    )
    delta_ulcer = (
        round(ulcer_b - ulcer_s, 4) if (ulcer_b is not None and ulcer_s is not None) else None
    )
    cagr_giveup = round(cagr_b - cagr_s, 4) if (cagr_b is not None and cagr_s is not None) else None
    if spec.objective_enum == "drawdown":
        be_pass = (
            ulcer_2x is not None
            and ulcer_b is not None
            and ulcer_2x < ulcer_b
            and cagr_2x is not None
            and cagr_b is not None
            and (cagr_b - cagr_2x) <= 1.0
        )
    else:
        be_pass = cagr_2x is not None and cagr_b is not None and cagr_2x > cagr_b

    return FastDevScreenMetrics(
        protocol_version=STRATEGY_PROTOCOL_VERSION_V1_3,
        engine_version=sp.engine_version_for_spec(spec),
        spec_hash=spec.spec_hash().lower(),
        data_fingerprint=fast_bundle_binary_fingerprint(spec, active_bundle, as_of=eff_as_of),
        dev_start=eval_dates[start_idx],
        dev_end=eval_dates[dev_end_idx],
        n_sessions_dev=n_dev,
        objective_enum=spec.objective_enum,
        dev_sharpe_b=round(dev_sharpe_b, 6) if dev_sharpe_b is not None else None,
        dev_max_dd_pct=round(mdd_s * 100.0, 4) if mdd_s is not None else None,
        bench_b_max_dd_pct=round(mdd_b * 100.0, 4) if mdd_b is not None else None,
        delta_mdd_pp=delta_mdd,
        dev_ulcer_pct=round(ulcer_s, 4) if ulcer_s is not None else None,
        bench_b_ulcer_pct=round(ulcer_b, 4) if ulcer_b is not None else None,
        delta_ulcer_pp=delta_ulcer,
        dev_cagr_b_pct=round(cagr_s, 4) if cagr_s is not None else None,
        bench_b_cagr_pct=round(cagr_b, 4) if cagr_b is not None else None,
        cagr_giveup_pp=cagr_giveup,
        dev_active_ratio=round(e_bar, 6),
        dev_annualized_turnover=round(ann_turn, 4),
        breakeven_pass=be_pass,
        stage_b_returns=tuple(strat_list) if include_returns else (),
    )


def fast_validate_strategy(
    spec: sp.StrategySpec,
    bundle: eng.MarketDataBundle,
    *,
    mode: verify_core.ValidationMode = "explore",
    oos_start: str = verify_core.FINAL_OOS_START,
    oos_peek_count: int = 0,
    fdr_pass: bool | None = None,
    n_trials_lineage: int = 1,
    empirical_sr_var: float | None = None,
    same_family_strategy_rows: int = 0,
    upstream_last_peek_oos_end: str | None = None,
    upstream_peek_end_unknown: bool = False,
    survivorship_unverified: bool = False,
    run_nulls: bool | None = None,
    run_plateau: bool | None = None,
    null_max_draws: int = NULL_MAX_DRAWS,
    bootstrap_resamples: int = BOOTSTRAP_RESAMPLES,
    vix_series: Sequence[tuple[str, float]] | None = None,
) -> StrategyValidationReport:
    """Execute Strategy Verification Protocol v1.3 (`strategy-proto-v1.3`) with NumPy fast path."""
    return validate_strategy(
        spec,
        bundle,
        mode=mode,
        oos_start=oos_start,
        oos_peek_count=oos_peek_count,
        fdr_pass=fdr_pass,
        n_trials_lineage=n_trials_lineage,
        empirical_sr_var=empirical_sr_var,
        same_family_strategy_rows=same_family_strategy_rows,
        upstream_last_peek_oos_end=upstream_last_peek_oos_end,
        upstream_peek_end_unknown=upstream_peek_end_unknown,
        survivorship_unverified=survivorship_unverified,
        run_nulls=run_nulls,
        run_plateau=run_plateau,
        null_max_draws=null_max_draws,
        bootstrap_resamples=bootstrap_resamples,
        vix_series=vix_series,
        _hooks=_V13_VALIDATION_HOOKS,
    )


__all__ = [
    "STRATEGY_PROTOCOL_VERSION_V1_3",
    "FastDevScreenMetrics",
    "fast_bundle_binary_fingerprint",
    "fast_eval_atr",
    "fast_eval_atr_pct_signal",
    "fast_eval_close_above_sma",
    "fast_eval_donchian_breakout",
    "fast_eval_drawdown_from_high",
    "fast_eval_drawdown_signal",
    "fast_eval_ema",
    "fast_eval_ema_cross",
    "fast_eval_realized_vol",
    "fast_eval_realized_vol_signal",
    "fast_eval_rel_strength",
    "fast_eval_rel_strength_signal",
    "fast_eval_roc",
    "fast_eval_tsmom",
    "fast_evaluate_primitive_node",
    "fast_evaluate_signal_tree",
    "fast_evaluate_strategy_plateau",
    "fast_politis_romano_ci",
    "fast_run_matched_nulls",
    "fast_run_strategy_backtest",
    "fast_screen_strategy_dev",
    "fast_validate_strategy",
]
