"""Pure-Python total-return, dividend-fact, and cash-accrual accounting engine (v3.3-p1b).

Strictly pure Python (standard library only, zero I/O, zero `pandas`/`numpy`, `BARE_IF_LIMIT = 0`).
Never reads or computes Yahoo `adjclose`; operates exclusively on split-adjusted raw tradeable
OHLC bars (`daily_bars`) plus immutable cash dividend facts (`dividends`).

Implements:
- `has_real_open` / `validate_real_open_window` (rejects flat bars like pre-2010 FRED series
  while passing legitimate dojis with `high > low`, never mixing fill conventions per date)
- `verify_total_return_coverage` fail-closed gate (`cash_yield == "US3M"` requires contiguous
  dividend coverage across the full evaluated window)
- `accrue_us3m_cash_return` Act/365 money-market fixing accrual (`<= 5` calendar days staleness
  allowance across bond-only holidays such as Columbus Day / Veterans Day; `> 5` days fails closed)
- `adjust_high_water_mark_for_dividend` raw-scale trailing-stop ex-dividend HWM adjustment
- `simulate_portfolio_returns` two-leg `next_open` (using close-drifted overnight holdings
  `w_{t-1}^{close}` and overnight-drifted open turnover) and 1-session-lag `next_close`,
  producing identical-weight Stage A and arithmetic-cost Stage B return streams
- `compute_cumulative_tr_index` (for `^SP500TR` cross-check fixtures) and
  `build_synthetic_shiller_tr_index` (explicitly tagged `data_tier = "synthetic_tr"` for
  pre-1993 SPX context and crisis anatomy only, never eligible for Stage B / OOS / promotion)
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from app.domain.bars import Bar

TOTAL_RETURN_VERSION = "tr-v1.0"
MAX_US3M_FIXING_STALE_CALENDAR_DAYS = 5
WEIGHT_SUM_TOLERANCE = 1e-9

FillConvention = Literal["next_open", "next_close"]
CashYieldMode = Literal["US3M", "none"]
ReturnBasis = Literal["total_return", "price_return_only"]
DataTier = Literal["tradeable_etf", "untradeable_index", "synthetic_tr"]


@dataclass(frozen=True)
class CostAssumptions:
    """Linear trading friction parameters in basis points (applied per one-way traded notional)."""

    commission_bps: float = 0.0
    spread_bps: float = 0.0
    slippage_bps: float = 0.0

    def __post_init__(self) -> None:
        for name, val in (
            ("commission_bps", self.commission_bps),
            ("spread_bps", self.spread_bps),
            ("slippage_bps", self.slippage_bps),
        ):
            if not math.isfinite(val) or val < 0.0:
                raise ValueError(f"invalid {name}: must be finite and >= 0, got {val!r}")
            else:
                pass

    @property
    def one_way_rate(self) -> float:
        return (self.commission_bps + 0.5 * self.spread_bps + self.slippage_bps) / 10_000.0


@dataclass(frozen=True)
class DividendCoverageWindow:
    """Contiguous date range `[synced_from, synced_to]` over which dividends were verified."""

    synced_from: str
    synced_to: str


@dataclass(frozen=True)
class DailyLegAccounting:
    """Single-session Stage A / Stage B return, turnover, cost waterfall, and drifted weights."""

    date: str
    r_stage_a: float
    r_stage_b: float
    turnover: float
    cost_commission: float
    cost_spread: float
    cost_slippage: float
    cash_accrual: float
    equity_a: float
    equity_b: float
    close_weights: Mapping[str, float]
    drifted_rebalance_weights: Mapping[str, float]


@dataclass(frozen=True)
class PortfolioState:
    """Immutable running portfolio accounting state carried between sessions."""

    close_weights: Mapping[str, float]
    equity_a: float
    equity_b: float
    total_turnover: float
    total_cost_commission: float
    total_cost_spread: float
    total_cost_slippage: float


@dataclass(frozen=True)
class SessionAccountingContext:
    """Validated per-run market/dividend/fixing inputs shared by `advance_session`."""

    dates: tuple[str, ...]
    symbols: tuple[str, ...]
    sym_set: frozenset[str]
    bars_by_symbol: Mapping[str, Mapping[str, Bar]]
    dividends_by_symbol: Mapping[str, Mapping[str, float]]
    fill_convention: FillConvention
    cash_yield: CashYieldMode
    return_basis: ReturnBasis
    costs: CostAssumptions
    fix_dates: tuple[str, ...]
    fix_rates: tuple[float, ...]
    max_stale_calendar_days: int
    comm_rate: float
    half_spread_rate: float
    slip_rate: float
    us3m_accruals: Mapping[tuple[str, str], float] = field(default_factory=dict)


@dataclass(frozen=True)
class PortfolioReturnSeries:
    """Complete deterministic Stage A vs Stage B daily accounting series."""

    dates: tuple[str, ...]
    symbols: tuple[str, ...]
    fill_convention: FillConvention
    cash_yield: CashYieldMode
    return_basis: ReturnBasis
    days: tuple[DailyLegAccounting, ...]
    final_equity_a: float
    final_equity_b: float
    total_turnover: float
    total_cost_commission: float
    total_cost_spread: float
    total_cost_slippage: float


def has_real_open(bar: Bar) -> bool:
    """True iff `bar` has finite positive OHLC and non-zero intraday range (`high > low`).

    Rejects flat/close-only bars (such as pre-2010 FRED index series where `o == h == l == c`)
    while passing legitimate equity dojis (`open == close` with `high > low`). Never relies on
    `volume`, which can be `None` for indices or synthetic fixtures.
    """
    vals = (bar.open, bar.high, bar.low, bar.close)
    if not all(math.isfinite(v) for v in vals):
        return False
    else:
        pass
    if min(vals) <= 0.0:
        return False
    else:
        pass
    return bar.high > bar.low


def validate_real_open_window(bars: Sequence[Bar], *, symbol: str = "") -> None:
    """Fail-closed check ensuring every bar in a `next_open` window satisfies `has_real_open`."""
    bad_dates = [b.date for b in bars if not has_real_open(b)]
    if bad_dates:
        label = symbol or "unknown"
        sample = ", ".join(bad_dates[:5])
        suffix = f" (+{len(bad_dates) - 5} more)" if len(bad_dates) > 5 else ""
        raise ValueError(
            f"has_real_open_failed: {label} lacks real open on {len(bad_dates)} session(s): "
            f"{sample}{suffix}"
        )
    else:
        pass


def verify_total_return_coverage(
    eval_start: str,
    eval_end: str,
    coverage_by_symbol: Mapping[str, DividendCoverageWindow | None],
    symbols: Sequence[str],
    *,
    cash_yield: CashYieldMode,
) -> ReturnBasis:
    """Enforce fail-closed total-return vs `US3M` cash-yield consistency.

    When `cash_yield == "US3M"`, every symbol must have verified contiguous `dividend_coverage`
    covering `[eval_start, eval_end]`, else raises
    `ValueError("total_return_required_for_cash_yield")`.
    When `cash_yield == "none"`, returns `"total_return"` if all symbols are covered, else
    `"price_return_only"`.
    """
    if eval_start > eval_end:
        raise ValueError(f"invalid evaluation window: {eval_start} > {eval_end}")
    else:
        pass

    missing: list[str] = []
    for sym in symbols:
        cov = coverage_by_symbol.get(sym)
        if cov is None or cov.synced_from > eval_start or cov.synced_to < eval_end:
            missing.append(sym)
        else:
            pass

    if cash_yield == "US3M":
        if missing:
            raise ValueError(
                f"total_return_required_for_cash_yield: missing dividend coverage over "
                f"[{eval_start}, {eval_end}] for {', '.join(missing)}"
            )
        else:
            return "total_return"
    elif cash_yield == "none":
        if missing:
            return "price_return_only"
        else:
            return "total_return"
    else:
        raise ValueError(f"unsupported cash_yield: {cash_yield!r}")


def _prepare_fixings(
    us3m_fixings: Sequence[tuple[str, float]],
) -> tuple[list[str], list[float]]:
    by_day: dict[str, float] = {}
    for d, raw_y in us3m_fixings:
        y = float(raw_y)
        if not math.isfinite(y):
            raise ValueError(f"non-finite US3M fixing on {d}: {raw_y!r}")
        else:
            pass
        by_day[d] = y
    ordered_days = sorted(by_day)
    return ordered_days, [by_day[d] for d in ordered_days]


def validate_us3m_fixings_for_dates(
    dates: Sequence[str],
    fix_dates: Sequence[str],
    *,
    max_stale_calendar_days: int = MAX_US3M_FIXING_STALE_CALENDAR_DAYS,
) -> None:
    """Validate O(T log T) that every date in `dates` has a non-stale US3M fixing `<= d`."""
    if not fix_dates:
        raise ValueError("us3m_fixing_stale_or_missing: empty us3m_fixings")
    else:
        pass
    for d in dates:
        pos = bisect.bisect_right(fix_dates, d) - 1
        if pos < 0:
            raise ValueError(f"us3m_fixing_stale_or_missing: no US3M fixing <= {d}")
        else:
            pass
        fixing_date = fix_dates[pos]
        gap_days = (date.fromisoformat(d) - date.fromisoformat(fixing_date)).days
        if gap_days > max_stale_calendar_days:
            raise ValueError(
                f"us3m_fixing_stale_or_missing: latest fixing {fixing_date} trails {d} "
                f"by {gap_days} calendar days (> {max_stale_calendar_days})"
            )
        else:
            pass


def _accrue_from_indexed_fixings(
    prev_date: str,
    cur_date: str,
    fix_dates: Sequence[str],
    fix_rates: Sequence[float],
    max_stale_calendar_days: int,
) -> float:
    prev_dt = date.fromisoformat(prev_date)
    cur_dt = date.fromisoformat(cur_date)
    delta_days = (cur_dt - prev_dt).days
    if delta_days <= 0:
        raise ValueError(f"dates must be strictly ascending: {prev_date} >= {cur_date}")
    else:
        pass

    pos = bisect.bisect_right(fix_dates, prev_date) - 1
    if pos < 0:
        raise ValueError(f"us3m_fixing_stale_or_missing: no US3M fixing <= {prev_date}")
    else:
        pass
    fixing_date = fix_dates[pos]
    gap_days = (prev_dt - date.fromisoformat(fixing_date)).days
    if gap_days > max_stale_calendar_days:
        raise ValueError(
            f"us3m_fixing_stale_or_missing: latest fixing {fixing_date} trails {prev_date} "
            f"by {gap_days} calendar days (> {max_stale_calendar_days})"
        )
    else:
        pass
    y_last = fix_rates[pos]
    return (y_last / 100.0) * (delta_days / 365.0)


def accrue_us3m_cash_return(
    prev_date: str,
    cur_date: str,
    us3m_fixings: Sequence[tuple[str, float]],
    *,
    max_stale_calendar_days: int = MAX_US3M_FIXING_STALE_CALENDAR_DAYS,
) -> float:
    """Accrue Act/365 cash return from `prev_date` to `cur_date` using latest `US3M` fixing.

    Uses the latest fixing with `fixing_date <= prev_date` (strictly causal). Allows up to
    `max_stale_calendar_days` (default 5) between `fixing_date` and `prev_date` for bond-only
    holidays (Columbus Day, Veterans Day); gaps > 5 calendar days fail closed. Negative yields
    are preserved faithfully (never clamped to zero).
    """
    if max_stale_calendar_days < 0:
        raise ValueError("max_stale_calendar_days must be >= 0")
    else:
        pass
    fix_dates, fix_rates = _prepare_fixings(us3m_fixings)
    return _accrue_from_indexed_fixings(
        prev_date, cur_date, fix_dates, fix_rates, max_stale_calendar_days
    )


def adjust_high_water_mark_for_dividend(hwm: float, cash_dividend: float) -> float:
    """Lower a raw-scale trailing-stop high-water mark by `cash_dividend` on `ex_date`."""
    if not math.isfinite(hwm) or hwm <= 0.0:
        raise ValueError(f"invalid high-water mark: {hwm!r}")
    else:
        pass
    if not math.isfinite(cash_dividend) or cash_dividend < 0.0:
        raise ValueError(f"invalid cash_dividend: {cash_dividend!r}")
    else:
        pass
    return max(0.0, hwm - cash_dividend)


def _validate_target_weights(
    weights: Mapping[str, float],
    symbol_set: frozenset[str],
    symbols: tuple[str, ...],
    day: str,
) -> dict[str, float]:
    unknown = set(weights.keys()) - symbol_set
    if unknown:
        raise ValueError(f"unknown weight symbol(s) on {day}: {sorted(unknown)}")
    else:
        pass
    cleaned: dict[str, float] = {}
    total = 0.0
    for sym in symbols:
        raw_w = weights.get(sym, 0.0)
        w = float(raw_w)
        if not math.isfinite(w) or w < 0.0 or w > 1.0:
            raise ValueError(f"invalid weight for {sym} on {day}: {raw_w!r} (must be in [0, 1])")
        else:
            pass
        cleaned[sym] = w
        total += w
    if total > 1.0 + WEIGHT_SUM_TOLERANCE:
        raise ValueError(f"weight sum {total:.12f} exceeds 1.0 on {day}")
    else:
        pass
    return cleaned


def prepare_accounting_context(
    dates: Sequence[str],
    bars_by_symbol: Mapping[str, Mapping[str, Bar]],
    dividends_by_symbol: Mapping[str, Mapping[str, float]],
    *,
    fill_convention: FillConvention,
    cash_yield: CashYieldMode,
    costs: CostAssumptions,
    us3m_fixings: Sequence[tuple[str, float]] | None = None,
    coverage_by_symbol: Mapping[str, DividendCoverageWindow | None] | None = None,
    symbols: Sequence[str] | None = None,
    max_stale_calendar_days: int = MAX_US3M_FIXING_STALE_CALENDAR_DAYS,
    required_return_basis: ReturnBasis | None = None,
) -> SessionAccountingContext:
    """Validate all market/dividend/US3M inputs once and build a reusable step context."""
    if fill_convention not in {"next_open", "next_close"}:
        raise ValueError(f"unsupported fill_convention: {fill_convention!r}")
    else:
        pass
    if max_stale_calendar_days < 0:
        raise ValueError("max_stale_calendar_days must be >= 0")
    else:
        pass
    if not dates:
        raise ValueError("dates must be non-empty")
    else:
        pass
    for idx in range(1, len(dates)):
        if dates[idx] <= dates[idx - 1]:
            raise ValueError(f"dates must be strictly ascending: {dates[idx - 1]} >= {dates[idx]}")
        else:
            pass

    ordered_syms = tuple(sorted(bars_by_symbol.keys())) if symbols is None else tuple(symbols)
    if not ordered_syms:
        raise ValueError("symbols must be non-empty")
    else:
        pass
    sym_set = frozenset(ordered_syms)
    if len(sym_set) != len(ordered_syms):
        raise ValueError("symbols must not contain duplicates")
    else:
        pass

    inferred_basis = verify_total_return_coverage(
        dates[0],
        dates[-1],
        coverage_by_symbol or {},
        ordered_syms,
        cash_yield=cash_yield,
    )
    if required_return_basis is not None:
        if required_return_basis not in {"total_return", "price_return_only"}:
            raise ValueError(f"unsupported return_basis: {required_return_basis!r}")
        else:
            pass
        if required_return_basis == "total_return" and inferred_basis != "total_return":
            raise ValueError(
                f"total_return_coverage_missing: declared total_return but dividend coverage "
                f"does not span [{dates[0]}, {dates[-1]}]"
            )
        else:
            pass
        return_basis: ReturnBasis = required_return_basis
    else:
        return_basis = inferred_basis

    if cash_yield == "US3M" and return_basis != "total_return":
        raise ValueError(
            "total_return_required_for_cash_yield: cash_yield='US3M' requires "
            "return_basis='total_return'"
        )
    else:
        pass

    us3m_accruals: dict[tuple[str, str], float] = {}
    if cash_yield == "US3M":
        if us3m_fixings is None:
            raise ValueError("us3m_fixing_stale_or_missing: us3m_fixings required for US3M mode")
        else:
            pass
        fix_dates_list, fix_rates_list = _prepare_fixings(us3m_fixings)
        fix_dates = tuple(fix_dates_list)
        fix_rates = tuple(fix_rates_list)
        validate_us3m_fixings_for_dates(
            dates, fix_dates, max_stale_calendar_days=max_stale_calendar_days
        )
        # Precompute exact Act/365 overnight accruals once per consecutive session pair.
        date_ords = [date.fromisoformat(d).toordinal() for d in dates]
        fix_ords = [date.fromisoformat(fd).toordinal() for fd in fix_dates]
        f_ptr = 0
        n_fix = len(fix_dates)
        for idx in range(1, len(dates)):
            prev_d = dates[idx - 1]
            cur_d = dates[idx]
            delta_days = date_ords[idx] - date_ords[idx - 1]
            while f_ptr + 1 < n_fix and fix_dates[f_ptr + 1] <= prev_d:
                f_ptr += 1
            if date_ords[idx - 1] - fix_ords[f_ptr] <= max_stale_calendar_days:
                us3m_accruals[(prev_d, cur_d)] = (fix_rates[f_ptr] / 100.0) * (delta_days / 365.0)
            else:
                pass
    else:
        fix_dates = ()
        fix_rates = ()

    date_set = frozenset(dates)
    for sym in ordered_syms:
        sym_bars = bars_by_symbol.get(sym)
        if sym_bars is None:
            raise ValueError(f"missing bars mapping for symbol {sym}")
        else:
            pass
        window_bars: list[Bar] = []
        for d in dates:
            bar = sym_bars.get(d)
            if bar is None:
                raise ValueError(f"missing bar for {sym} on {d}")
            else:
                pass
            if not math.isfinite(bar.close) or bar.close <= 0.0:
                raise ValueError(f"invalid close for {sym} on {d}: {bar.close!r}")
            else:
                pass
            window_bars.append(bar)
        if fill_convention == "next_open":
            validate_real_open_window(window_bars, symbol=sym)
        else:
            pass
        sym_divs = dividends_by_symbol.get(sym, {})
        for ex_d, raw_div in sym_divs.items():
            div_val = float(raw_div)
            if not math.isfinite(div_val) or div_val < 0.0:
                raise ValueError(f"invalid dividend for {sym} on {ex_d}: {raw_div!r}")
            else:
                pass
            if (
                return_basis == "total_return"
                and div_val > 0.0
                and dates[0] < ex_d <= dates[-1]
                and ex_d not in date_set
            ):
                raise ValueError(
                    f"unmatched_dividend_ex_date: {sym} has dividend on {ex_d} "
                    f"absent from simulation dates"
                )
            else:
                pass

    return SessionAccountingContext(
        dates=tuple(dates),
        symbols=ordered_syms,
        sym_set=sym_set,
        bars_by_symbol=bars_by_symbol,
        dividends_by_symbol=dividends_by_symbol,
        fill_convention=fill_convention,
        cash_yield=cash_yield,
        return_basis=return_basis,
        costs=costs,
        fix_dates=fix_dates,
        fix_rates=fix_rates,
        max_stale_calendar_days=max_stale_calendar_days,
        comm_rate=costs.commission_bps / 10_000.0,
        half_spread_rate=(0.5 * costs.spread_bps) / 10_000.0,
        slip_rate=costs.slippage_bps / 10_000.0,
        us3m_accruals=us3m_accruals,
    )


def init_portfolio_state(
    ctx: SessionAccountingContext,
) -> tuple[PortfolioState, DailyLegAccounting]:
    """Initialize Day-0 all-cash accounting state (`equity = 1.0`, `close_weights = 0`)."""
    zero_weights = {sym: 0.0 for sym in ctx.symbols}
    state = PortfolioState(
        close_weights=dict(zero_weights),
        equity_a=1.0,
        equity_b=1.0,
        total_turnover=0.0,
        total_cost_commission=0.0,
        total_cost_spread=0.0,
        total_cost_slippage=0.0,
    )
    day0 = DailyLegAccounting(
        date=ctx.dates[0],
        r_stage_a=0.0,
        r_stage_b=0.0,
        turnover=0.0,
        cost_commission=0.0,
        cost_spread=0.0,
        cost_slippage=0.0,
        cash_accrual=0.0,
        equity_a=1.0,
        equity_b=1.0,
        close_weights=dict(zero_weights),
        drifted_rebalance_weights=dict(zero_weights),
    )
    return state, day0


def advance_session(
    state: PortfolioState,
    prev_d: str,
    cur_d: str,
    target_weights: Mapping[str, float],
    ctx: SessionAccountingContext,
    *,
    hold_drifted: bool = False,
) -> tuple[PortfolioState, DailyLegAccounting]:
    """Advance portfolio accounting across one session `prev_d -> cur_d` using `target_weights`.

    Single source of truth shared by `simulate_portfolio_returns` and `strategy_engine`:
    Stage B deducts arithmetic friction against prior-close equity so Stage B returns remain
    strictly linear in any scalar cost multiplier `m`. When `hold_drifted=True` (used by
    `strategy/2` on cadence-held / band-held sessions without protective stop exits), the
    portfolio skips trading at the rebalance boundary and lets prior positions drift naturally
    with exactly `0.0` turnover and `0.0` friction cost.
    """
    w_target = _validate_target_weights(target_weights, ctx.sym_set, ctx.symbols, prev_d)
    w_close = state.close_weights
    if ctx.cash_yield == "US3M":
        cached_c = ctx.us3m_accruals.get((prev_d, cur_d))
        if cached_c is not None:
            c_on = cached_c
        else:
            c_on = _accrue_from_indexed_fixings(
                prev_d, cur_d, ctx.fix_dates, ctx.fix_rates, ctx.max_stale_calendar_days
            )
    else:
        c_on = 0.0
    cash_prev = max(0.0, 1.0 - sum(w_close.values()))

    if ctx.fill_convention == "next_open":
        r_on_by_sym: dict[str, float] = {}
        risky_on = 0.0
        for sym in ctx.symbols:
            prev_bar = ctx.bars_by_symbol[sym][prev_d]
            cur_bar = ctx.bars_by_symbol[sym][cur_d]
            div_t = (
                float(ctx.dividends_by_symbol.get(sym, {}).get(cur_d, 0.0))
                if ctx.return_basis == "total_return"
                else 0.0
            )
            r_on = (cur_bar.open + div_t) / prev_bar.close - 1.0
            r_on_by_sym[sym] = r_on
            risky_on += w_close[sym] * r_on
        g_on = 1.0 + risky_on + cash_prev * c_on
        if not math.isfinite(g_on) or g_on <= 0.0:
            raise ValueError(f"non-positive overnight gross factor on {cur_d}: {g_on!r}")
        else:
            pass
        w_drift = {sym: (w_close[sym] * (1.0 + r_on_by_sym[sym])) / g_on for sym in ctx.symbols}
        if hold_drifted:
            w_eff = w_drift
            turnover = 0.0
        else:
            w_eff = w_target
            turnover = sum(abs(w_target[sym] - w_drift[sym]) for sym in ctx.symbols)

        r_id_by_sym: dict[str, float] = {}
        risky_id = 0.0
        for sym in ctx.symbols:
            cur_bar = ctx.bars_by_symbol[sym][cur_d]
            r_id = cur_bar.close / cur_bar.open - 1.0
            r_id_by_sym[sym] = r_id
            risky_id += w_eff[sym] * r_id
        g_id = 1.0 + risky_id
        if not math.isfinite(g_id) or g_id <= 0.0:
            raise ValueError(f"non-positive intraday gross factor on {cur_d}: {g_id!r}")
        else:
            pass
        w_close_next = {sym: (w_eff[sym] * (1.0 + r_id_by_sym[sym])) / g_id for sym in ctx.symbols}
        r_a = g_on * g_id - 1.0
    else:
        r_cc_by_sym: dict[str, float] = {}
        risky_cc = 0.0
        for sym in ctx.symbols:
            prev_bar = ctx.bars_by_symbol[sym][prev_d]
            cur_bar = ctx.bars_by_symbol[sym][cur_d]
            div_t = (
                float(ctx.dividends_by_symbol.get(sym, {}).get(cur_d, 0.0))
                if ctx.return_basis == "total_return"
                else 0.0
            )
            r_cc = (cur_bar.close + div_t) / prev_bar.close - 1.0
            r_cc_by_sym[sym] = r_cc
            risky_cc += w_close[sym] * r_cc
        g_cc = 1.0 + risky_cc + cash_prev * c_on
        if not math.isfinite(g_cc) or g_cc <= 0.0:
            raise ValueError(f"non-positive close-to-close gross factor on {cur_d}: {g_cc!r}")
        else:
            pass
        w_drift = {sym: (w_close[sym] * (1.0 + r_cc_by_sym[sym])) / g_cc for sym in ctx.symbols}
        if hold_drifted:
            turnover = 0.0
            w_close_next = dict(w_drift)
        else:
            turnover = sum(abs(w_target[sym] - w_drift[sym]) for sym in ctx.symbols)
            w_close_next = dict(w_target)
        r_a = g_cc - 1.0

    cost_comm = turnover * ctx.comm_rate
    cost_spread = turnover * ctx.half_spread_rate
    cost_slip = turnover * ctx.slip_rate
    r_b = r_a - (cost_comm + cost_spread + cost_slip)
    if not math.isfinite(r_b) or 1.0 + r_b <= 0.0:
        raise ValueError(f"non-positive Stage B gross factor on {cur_d}: {1.0 + r_b!r}")
    else:
        pass

    next_equity_a = state.equity_a * (1.0 + r_a)
    next_equity_b = state.equity_b * (1.0 + r_b)
    next_state = PortfolioState(
        close_weights=dict(w_close_next),
        equity_a=next_equity_a,
        equity_b=next_equity_b,
        total_turnover=state.total_turnover + turnover,
        total_cost_commission=state.total_cost_commission + cost_comm,
        total_cost_spread=state.total_cost_spread + cost_spread,
        total_cost_slippage=state.total_cost_slippage + cost_slip,
    )
    record = DailyLegAccounting(
        date=cur_d,
        r_stage_a=r_a,
        r_stage_b=r_b,
        turnover=turnover,
        cost_commission=cost_comm,
        cost_spread=cost_spread,
        cost_slippage=cost_slip,
        cash_accrual=c_on,
        equity_a=next_equity_a,
        equity_b=next_equity_b,
        close_weights=dict(w_close_next),
        drifted_rebalance_weights=dict(w_drift),
    )
    return next_state, record


def simulate_portfolio_returns(
    dates: Sequence[str],
    bars_by_symbol: Mapping[str, Mapping[str, Bar]],
    dividends_by_symbol: Mapping[str, Mapping[str, float]],
    target_weights: Sequence[Mapping[str, float]],
    *,
    fill_convention: FillConvention,
    cash_yield: CashYieldMode,
    costs: CostAssumptions,
    us3m_fixings: Sequence[tuple[str, float]] | None = None,
    coverage_by_symbol: Mapping[str, DividendCoverageWindow | None] | None = None,
    symbols: Sequence[str] | None = None,
    max_stale_calendar_days: int = MAX_US3M_FIXING_STALE_CALENDAR_DAYS,
    required_return_basis: ReturnBasis | None = None,
) -> PortfolioReturnSeries:
    """Compute Stage A (frictionless) and Stage B (arithmetic friction) returns on identical `w_t`.

    Thin loop over `advance_session` (docs/modules/strategies.md §3.2).
    """
    if not dates:
        raise ValueError("dates must be non-empty")
    else:
        pass
    if len(target_weights) != len(dates):
        raise ValueError(
            f"target_weights length ({len(target_weights)}) != dates length ({len(dates)})"
        )
    else:
        pass

    ctx = prepare_accounting_context(
        dates,
        bars_by_symbol,
        dividends_by_symbol,
        fill_convention=fill_convention,
        cash_yield=cash_yield,
        costs=costs,
        us3m_fixings=us3m_fixings,
        coverage_by_symbol=coverage_by_symbol,
        symbols=symbols,
        max_stale_calendar_days=max_stale_calendar_days,
        required_return_basis=required_return_basis,
    )
    validated_targets = [
        _validate_target_weights(target_weights[i], ctx.sym_set, ctx.symbols, ctx.dates[i])
        for i in range(len(ctx.dates))
    ]
    state, day0 = init_portfolio_state(ctx)
    day_records: list[DailyLegAccounting] = [day0]
    for t in range(1, len(ctx.dates)):
        state, rec = advance_session(
            state, ctx.dates[t - 1], ctx.dates[t], validated_targets[t - 1], ctx
        )
        day_records.append(rec)

    return PortfolioReturnSeries(
        dates=ctx.dates,
        symbols=ctx.symbols,
        fill_convention=ctx.fill_convention,
        cash_yield=ctx.cash_yield,
        return_basis=ctx.return_basis,
        days=tuple(day_records),
        final_equity_a=state.equity_a,
        final_equity_b=state.equity_b,
        total_turnover=state.total_turnover,
        total_cost_commission=state.total_cost_commission,
        total_cost_spread=state.total_cost_spread,
        total_cost_slippage=state.total_cost_slippage,
    )


def compute_cumulative_tr_index(
    bars: Sequence[Bar],
    dividends_by_date: Mapping[str, float],
    *,
    base: float = 100.0,
) -> list[tuple[str, float]]:
    """Compute a strictly causal forward cumulative total-return index from raw bars + dividends.

    `TR_0 = base`, `TR_t = TR_{t-1} * (C_t + D_t) / C_{t-1}`. Depends exclusively on bars and
    dividends up to `<= t` (zero lookahead; unlike backward Yahoo `adjclose`, future dividends
    never mutate past values). Shared by causal strategy signal primitives and `^SP500TR`
    cross-check fixtures. Never persisted to SQLite.
    """
    if not bars:
        return []
    else:
        pass
    if not math.isfinite(base) or base <= 0.0:
        raise ValueError(f"base must be finite positive, got {base!r}")
    else:
        pass
    if not math.isfinite(bars[0].close) or bars[0].close <= 0.0:
        raise ValueError(f"invalid close around {bars[0].date}")
    else:
        pass
    out: list[tuple[str, float]] = [(bars[0].date, float(base))]
    level = float(base)
    for idx in range(1, len(bars)):
        if bars[idx].date <= bars[idx - 1].date:
            raise ValueError(
                f"bars must be strictly ascending: {bars[idx - 1].date} >= {bars[idx].date}"
            )
        else:
            pass
        prev_c = bars[idx - 1].close
        cur_c = bars[idx].close
        if not math.isfinite(prev_c) or prev_c <= 0.0 or not math.isfinite(cur_c) or cur_c <= 0.0:
            raise ValueError(f"invalid close around {bars[idx].date}")
        else:
            pass
        div_t = float(dividends_by_date.get(bars[idx].date, 0.0))
        if not math.isfinite(div_t) or div_t < 0.0:
            raise ValueError(f"invalid dividend on {bars[idx].date}: {div_t!r}")
        else:
            pass
        level *= (cur_c + div_t) / prev_c
        out.append((bars[idx].date, level))
    return out


def build_synthetic_shiller_tr_index(
    bars: Sequence[Bar],
    monthly_div_yield_pct: Mapping[str, float],
    *,
    base: float = 100.0,
) -> tuple[DataTier, list[tuple[str, float]]]:
    """Build a `synthetic_tr` pre-1993 SPX index spreading monthly Shiller yield across sessions.

    Explicitly returns `data_tier = "synthetic_tr"`: permitted ONLY for long-history context and
    crisis anatomy tables, NEVER eligible for Stage B, OOS, or promotion verdicts.
    """
    if not bars:
        return "synthetic_tr", []
    else:
        pass
    if not math.isfinite(base) or base <= 0.0:
        raise ValueError(f"base must be finite positive, got {base!r}")
    else:
        pass
    if not math.isfinite(bars[0].close) or bars[0].close <= 0.0:
        raise ValueError(f"invalid close around {bars[0].date}")
    else:
        pass
    for idx in range(1, len(bars)):
        if bars[idx].date <= bars[idx - 1].date:
            raise ValueError(
                f"bars must be strictly ascending: {bars[idx - 1].date} >= {bars[idx].date}"
            )
        else:
            pass

    month_counts: dict[str, int] = {}
    for b in bars:
        ym = b.date[:7]
        month_counts[ym] = month_counts.get(ym, 0) + 1

    out: list[tuple[str, float]] = [(bars[0].date, float(base))]
    level = float(base)
    for idx in range(1, len(bars)):
        prev_c = bars[idx - 1].close
        cur_c = bars[idx].close
        if not math.isfinite(prev_c) or prev_c <= 0.0 or not math.isfinite(cur_c) or cur_c <= 0.0:
            raise ValueError(f"invalid close around {bars[idx].date}")
        else:
            pass
        ym = bars[idx].date[:7]
        raw_yield = monthly_div_yield_pct.get(ym)
        if raw_yield is None:
            raise ValueError(f"missing Shiller monthly dividend yield for {ym}")
        else:
            pass
        y_pct = float(raw_yield)
        if not math.isfinite(y_pct) or y_pct < 0.0:
            raise ValueError(f"invalid Shiller dividend yield for {ym}: {raw_yield!r}")
        else:
            pass
        daily_div_ret = (y_pct / 100.0) / 12.0 / month_counts[ym]
        level *= (cur_c / prev_c) + daily_div_ret
        out.append((bars[idx].date, level))
    return "synthetic_tr", out


__all__ = [
    "MAX_US3M_FIXING_STALE_CALENDAR_DAYS",
    "TOTAL_RETURN_VERSION",
    "WEIGHT_SUM_TOLERANCE",
    "CashYieldMode",
    "CostAssumptions",
    "DailyLegAccounting",
    "DataTier",
    "DividendCoverageWindow",
    "FillConvention",
    "PortfolioReturnSeries",
    "PortfolioState",
    "ReturnBasis",
    "SessionAccountingContext",
    "accrue_us3m_cash_return",
    "adjust_high_water_mark_for_dividend",
    "advance_session",
    "build_synthetic_shiller_tr_index",
    "compute_cumulative_tr_index",
    "has_real_open",
    "init_portfolio_state",
    "prepare_accounting_context",
    "simulate_portfolio_returns",
    "validate_real_open_window",
    "validate_us3m_fixings_for_dates",
    "verify_total_return_coverage",
]
