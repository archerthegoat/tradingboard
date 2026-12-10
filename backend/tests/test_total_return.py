"""Comprehensive unit & boundary tests for pure-Python `app.domain.total_return` (v3.3-p1b)."""

from __future__ import annotations

import ast
import math
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.domain import total_return as tr
from app.domain.bars import Bar

ALLOWED_TR_IMPORTS = frozenset(
    {
        "__future__",
        "app.domain.bars",
        "bisect",
        "collections.abc",
        "dataclasses",
        "datetime",
        "math",
        "typing",
    }
)


def _bar(day: str, o: float, c: float, spread: float = 1.0, vol: float | None = 1e6) -> Bar:
    hi = max(o, c) + spread
    lo = max(0.01, min(o, c) - spread)
    return Bar(day, o, hi, lo, c, vol)


def test_total_return_imports_only_stdlib_and_bars() -> None:
    """`total_return.py` must be pure Python, zero I/O, zero numpy/pandas."""
    path = Path(tr.__file__).resolve()
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                raise AssertionError(f"relative import forbidden: level={node.level}")
            else:
                pass
            if node.module is not None:
                found.add(node.module)
            else:
                pass
        else:
            pass
    unexpected = found - ALLOWED_TR_IMPORTS
    assert not unexpected, f"Unexpected imports in total_return.py: {sorted(unexpected)}"


def test_global_adjclose_ban_across_backend_app() -> None:
    """Ban any code identifier or non-docstring string literal referencing `adjclose` in app/."""
    app_root = Path(tr.__file__).resolve().parents[1]
    violations: list[str] = []

    for py_file in sorted(app_root.rglob("*.py")):
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))

        # Collect docstring node IDs so explanatory docstrings ("never adjclose") are allowed.
        docstring_nodes: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                if (
                    node.body
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)
                ):
                    docstring_nodes.add(id(node.body[0].value))
                else:
                    pass
            else:
                pass

        rel = py_file.relative_to(app_root)
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and "adjclose" in node.id.lower().replace("_", ""):
                violations.append(f"{rel}:{node.lineno} Name={node.id}")
            elif isinstance(node, ast.Attribute) and "adjclose" in node.attr.lower().replace(
                "_", ""
            ):
                violations.append(f"{rel}:{node.lineno} Attr={node.attr}")
            elif isinstance(node, ast.arg) and "adjclose" in node.arg.lower().replace("_", ""):
                violations.append(f"{rel}:{node.lineno} Arg={node.arg}")
            elif (
                isinstance(node, ast.keyword)
                and node.arg is not None
                and "adjclose" in node.arg.lower().replace("_", "")
            ):
                violations.append(f"{rel}:{node.lineno} Kwarg={node.arg}")
            elif isinstance(node, ast.alias) and (
                "adjclose" in node.name.lower().replace("_", "")
                or (node.asname is not None and "adjclose" in node.asname.lower().replace("_", ""))
            ):
                violations.append(f"{rel}:{node.lineno} Alias={node.name} as {node.asname}")
            elif isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ) and "adjclose" in node.name.lower().replace("_", ""):
                violations.append(f"{rel}:{node.lineno} Def={node.name}")
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstring_nodes
                and "adjclose" in node.value.lower().replace("_", "")
            ):
                violations.append(f"{rel}:{node.lineno} Str={node.value!r}")
            else:
                pass

    assert not violations, f"Forbidden adjclose reference(s) found in backend/app: {violations}"


def test_has_real_open_doji_vs_fred_flat_bar() -> None:
    # Legitimate doji: open == close, high > low -> PASS even when volume is None.
    assert tr.has_real_open(Bar("2025-01-02", 100.0, 101.0, 99.0, 100.0, None)) is True
    # FRED flat bar: o == h == l == c -> FAIL even with synthetic volume.
    assert tr.has_real_open(Bar("2005-01-03", 1500.0, 1500.0, 1500.0, 1500.0, 1e8)) is False
    # Non-positive or NaN -> FAIL.
    assert tr.has_real_open(Bar("2025-01-02", 0.0, 101.0, 0.0, 100.0, 1e6)) is False
    assert tr.has_real_open(Bar("2025-01-02", math.nan, 101.0, 99.0, 100.0, 1e6)) is False

    with pytest.raises(ValueError, match="has_real_open_failed.*2005-01-03"):
        tr.validate_real_open_window(
            [
                Bar("2005-01-03", 1500.0, 1500.0, 1500.0, 1500.0, None),
                Bar("2005-01-04", 1500.0, 1510.0, 1495.0, 1505.0, 1e7),
            ],
            symbol="NDX",
        )


def test_60_40_two_day_close_drifted_overnight_matches_exact_shares() -> None:
    """Prove `next_open` uses close-drifted holdings `w_{t-1}^{close}`, not target `w_{t-1}`.

    A 60/40 portfolio enters at open of day 1, experiences a large intraday divergence on day 1,
    and holds overnight into day 2 before rebalancing at open of day 2. Compare against exact
    dollar/share bookkeeping and verify strict divergence from naive target-weight overnight.
    """
    dates = ["2025-01-02", "2025-01-03", "2025-01-06"]
    bars = {
        "ETF_A": {
            "2025-01-02": _bar("2025-01-02", 100.0, 100.0),
            "2025-01-03": _bar("2025-01-03", 100.0, 120.0),  # +20% intraday!
            "2025-01-06": _bar("2025-01-06", 132.0, 132.0),  # +10% overnight
        },
        "ETF_B": {
            "2025-01-02": _bar("2025-01-02", 100.0, 100.0),
            "2025-01-03": _bar("2025-01-03", 100.0, 90.0),  # -10% intraday!
            "2025-01-06": _bar("2025-01-06", 81.0, 81.0),  # -10% overnight
        },
    }
    cov = {
        "ETF_A": tr.DividendCoverageWindow("2025-01-02", "2025-01-06"),
        "ETF_B": tr.DividendCoverageWindow("2025-01-02", "2025-01-06"),
    }
    targets = [
        {"ETF_A": 0.60, "ETF_B": 0.40},  # executes at open of day 1
        {"ETF_A": 0.60, "ETF_B": 0.40},  # rebalances back to 60/40 at open of day 2
        {"ETF_A": 0.60, "ETF_B": 0.40},
    ]
    res = tr.simulate_portfolio_returns(
        dates,
        bars,
        {},
        targets,
        fill_convention="next_open",
        cash_yield="none",
        costs=tr.CostAssumptions(commission_bps=0.0, spread_bps=0.0, slippage_bps=0.0),
        coverage_by_symbol=cov,
    )

    # Exact share-count bookkeeping starting with $1.00 cash on day 0:
    # Open day 1: buy 0.60/100 = 0.006 sh of A, 0.40/100 = 0.004 sh of B.
    # Close day 1: equity = 0.006*120 + 0.004*90 = 0.72 + 0.36 = 1.08.
    #   close weights = (0.72/1.08, 0.36/1.08) = (2/3, 1/3).
    # Open day 2: value = 0.006*132 + 0.004*81 = 0.792 + 0.324 = 1.116.
    #   r_on(day 2) = 1.116 / 1.08 - 1 = 1/30 = 0.0333333333...
    #   drifted open weights = (0.792/1.116, 0.324/1.116).
    # Compare naive (buggy) target-weight overnight: 0.60*0.10 + 0.40*(-0.10) = +0.02 (WRONG!).
    expected_eq_day1 = 1.08
    expected_eq_day2 = 1.116
    assert abs(res.days[1].equity_a - expected_eq_day1) < 1e-12
    assert abs(res.days[2].equity_a - expected_eq_day2) < 1e-12
    assert abs(res.days[1].close_weights["ETF_A"] - (2.0 / 3.0)) < 1e-12
    assert abs(res.days[1].close_weights["ETF_B"] - (1.0 / 3.0)) < 1e-12
    # Strictly different from naive target-weight overnight return (0.02):
    assert abs(res.days[2].r_stage_a - 0.02) > 0.013

    expected_drift_a = 0.792 / 1.116
    expected_drift_b = 0.324 / 1.116
    expected_turnover_day2 = abs(0.60 - expected_drift_a) + abs(0.40 - expected_drift_b)
    assert abs(res.days[2].turnover - expected_turnover_day2) < 1e-12


def test_turnover_full_switch_and_reality_gap_waterfall() -> None:
    """Pin turnover = sum(|dw|) over risky assets (full A->B switch = 2.0 -> cost 2k) and
    verify exact Reality Gap arithmetic additivity + second-order bound vs multiplicative cost."""
    dates = ["2025-01-02", "2025-01-03", "2025-01-06"]
    bars = {
        "ETF_A": {
            "2025-01-02": _bar("2025-01-02", 100.0, 100.0),
            "2025-01-03": _bar("2025-01-03", 100.0, 100.0),
            "2025-01-06": _bar("2025-01-06", 102.0, 102.0),  # +2% overnight
        },
        "ETF_B": {
            "2025-01-02": _bar("2025-01-02", 100.0, 100.0),
            "2025-01-03": _bar("2025-01-03", 100.0, 100.0),
            "2025-01-06": _bar("2025-01-06", 100.0, 100.0),
        },
    }
    targets = [
        {"ETF_A": 1.0, "ETF_B": 0.0},  # Day 1 entry: turnover = 1.0
        {"ETF_A": 0.0, "ETF_B": 1.0},  # Day 2 full rotation A -> B: turnover = 2.0
        {"ETF_A": 0.0, "ETF_B": 1.0},
    ]
    costs = tr.CostAssumptions(commission_bps=1.0, spread_bps=2.0, slippage_bps=3.0)
    k = costs.one_way_rate  # (1 + 1 + 3) / 10000 = 0.0005
    assert abs(k - 0.0005) < 1e-15

    res = tr.simulate_portfolio_returns(
        dates,
        bars,
        {},
        targets,
        fill_convention="next_open",
        cash_yield="none",
        costs=costs,
    )
    assert res.return_basis == "price_return_only"
    assert abs(res.days[1].turnover - 1.0) < 1e-12
    assert abs(res.days[2].turnover - 2.0) < 1e-12

    d2 = res.days[2]
    total_cost_d2 = d2.cost_commission + d2.cost_spread + d2.cost_slippage
    assert abs(total_cost_d2 - 2.0 * k) < 1e-15
    assert abs((d2.r_stage_a - d2.r_stage_b) - total_cost_d2) < 1e-15

    # Verify arithmetic vs exact post-overnight cost gap is bounded by T * k * |r_A|.
    exact_r_b = d2.r_stage_a - d2.turnover * k * (1.0 + d2.r_stage_a)
    assert abs(d2.r_stage_b - exact_r_b) <= d2.turnover * k * abs(d2.r_stage_a) + 1e-15


def test_ex_dividend_overnight_uses_old_weight_and_hwm_adjustment() -> None:
    """Entering at open on ex-date must NOT earn the overnight ex-dividend return."""
    dates = ["2025-03-19", "2025-03-20", "2025-03-21"]
    bars = {
        "ETF_BROAD": {
            "2025-03-19": _bar("2025-03-19", 100.0, 100.0),
            # Ex-dividend $2.00 on 2025-03-20; price drops $2 at open (flat economic return)
            "2025-03-20": _bar("2025-03-20", 98.0, 98.0),
            "2025-03-21": _bar("2025-03-21", 98.0, 100.0),
        }
    }
    divs = {"ETF_BROAD": {"2025-03-20": 2.0}}
    cov = {"ETF_BROAD": tr.DividendCoverageWindow("2025-03-19", "2025-03-21")}
    us3m = [("2025-03-19", 4.0), ("2025-03-20", 4.0)]

    # Strategy enters at open of 2025-03-20 (was 100% cash overnight 03-19 -> 03-20).
    res_enter = tr.simulate_portfolio_returns(
        dates,
        bars,
        divs,
        [{"ETF_BROAD": 1.0}, {"ETF_BROAD": 1.0}, {"ETF_BROAD": 1.0}],
        fill_convention="next_open",
        cash_yield="US3M",
        costs=tr.CostAssumptions(),
        us3m_fixings=us3m,
        coverage_by_symbol=cov,
    )
    assert res_enter.return_basis == "total_return"
    # Overnight 03-19 -> 03-20 earned ONLY 1-day US3M cash (not equity dividend/gap).
    expected_cash_day1 = (4.0 / 100.0) * (1.0 / 365.0)
    assert abs(res_enter.days[1].r_stage_a - expected_cash_day1) < 1e-12

    # Strategy already held on 03-20 overnight? Test via 4-day series where held on ex-date:
    dates4 = ["2025-03-18", "2025-03-19", "2025-03-20", "2025-03-21"]
    bars4 = {
        "ETF_BROAD": {
            "2025-03-18": _bar("2025-03-18", 100.0, 100.0),
            "2025-03-19": _bar("2025-03-19", 100.0, 100.0),
            "2025-03-20": _bar("2025-03-20", 98.0, 98.0),  # ex-div $2 -> (98 + 2)/100 - 1 = 0
            "2025-03-21": _bar("2025-03-21", 98.0, 98.0),
        }
    }
    cov4 = {"ETF_BROAD": tr.DividendCoverageWindow("2025-03-18", "2025-03-21")}
    us3m4 = [("2025-03-18", 4.0), ("2025-03-19", 4.0), ("2025-03-20", 4.0)]
    res_held = tr.simulate_portfolio_returns(
        dates4,
        bars4,
        divs,
        [{"ETF_BROAD": 1.0}, {"ETF_BROAD": 1.0}, {"ETF_BROAD": 1.0}, {"ETF_BROAD": 1.0}],
        fill_convention="next_open",
        cash_yield="US3M",
        costs=tr.CostAssumptions(),
        us3m_fixings=us3m4,
        coverage_by_symbol=cov4,
    )
    # On ex-date 03-20, held equity return = (98 + 2) / 100 - 1 = 0.0 (no phantom -2% loss!).
    assert abs(res_held.days[2].r_stage_a) < 1e-12

    # Raw-scale trailing stop HWM adjustment on ex-date.
    assert tr.adjust_high_water_mark_for_dividend(100.0, 2.0) == 98.0
    assert tr.adjust_high_water_mark_for_dividend(1.5, 2.0) == 0.0
    with pytest.raises(ValueError, match="invalid cash_dividend"):
        tr.adjust_high_water_mark_for_dividend(100.0, -0.5)


def test_next_close_one_session_lag_and_flat_bars_allowed() -> None:
    """`next_close` executes close-(t-1) target at close-t and accepts flat bars."""
    dates = ["2005-01-03", "2005-01-04", "2005-01-05"]
    bars = {
        "NDX": {
            "2005-01-03": Bar("2005-01-03", 100.0, 100.0, 100.0, 100.0, None),
            "2005-01-04": Bar("2005-01-04", 110.0, 110.0, 110.0, 110.0, None),
            "2005-01-05": Bar("2005-01-05", 121.0, 121.0, 121.0, 121.0, None),
        }
    }
    res = tr.simulate_portfolio_returns(
        dates,
        bars,
        {},
        [{"NDX": 1.0}, {"NDX": 1.0}, {"NDX": 1.0}],
        fill_convention="next_close",
        cash_yield="none",
        costs=tr.CostAssumptions(commission_bps=5.0),
    )
    # Day 0: all cash.
    # Day 1: still cash on 01-03 -> 01-04 (0% return), buys at close of 01-04 (turnover 1.0).
    # Day 2: earns full +10% return on 01-04 -> 01-05 (110 -> 121).
    assert abs(res.days[1].r_stage_a - 0.0) < 1e-12
    assert abs(res.days[1].turnover - 1.0) < 1e-12
    assert abs(res.days[1].r_stage_b - (-0.0005)) < 1e-12
    assert abs(res.days[2].r_stage_a - 0.10) < 1e-12
    assert abs(res.days[2].turnover - 0.0) < 1e-12


def test_us3m_accrual_columbus_day_911_stale_fail_closed_and_negative_yield() -> None:
    # Columbus Day (Mon 2025-10-13): US bonds closed, equities trade; Fri 2025-10-10 fixing
    # trails Mon 2025-10-13 by 3 calendar days (<= 5 -> PASS).
    r_col = tr.accrue_us3m_cash_return(
        "2025-10-13",
        "2025-10-14",
        [("2025-10-10", 4.38)],
    )
    assert abs(r_col - (0.0438 * 1.0 / 365.0)) < 1e-12

    # 9/11 2001: market closed Tue Sep 11 .. Fri Sep 14, reopened Mon Sep 17 (delta=7 days)
    # at Sep-10 fixing (gap = 0 days <= 5 -> PASS).
    r_911 = tr.accrue_us3m_cash_return(
        "2001-09-10",
        "2001-09-17",
        [("2001-09-10", 3.25)],
    )
    assert abs(r_911 - (0.0325 * 7.0 / 365.0)) < 1e-12

    # 6 calendar days stale -> FAIL CLOSED.
    with pytest.raises(ValueError, match="us3m_fixing_stale_or_missing"):
        tr.accrue_us3m_cash_return("2025-10-16", "2025-10-17", [("2025-10-10", 4.38)])

    # Negative yield preserved faithfully (never clamped to 0).
    r_neg = tr.accrue_us3m_cash_return("2020-03-26", "2020-03-27", [("2020-03-26", -0.05)])
    assert r_neg < 0.0
    assert abs(r_neg - (-0.0005 / 365.0)) < 1e-15


def test_fail_closed_total_return_coverage_gate_and_weight_guards() -> None:
    dates = ["2025-01-02", "2025-01-03"]
    bars = {
        "ETF_ZERO_DIV": {
            "2025-01-02": _bar("2025-01-02", 100.0, 100.0),
            "2025-01-03": _bar("2025-01-03", 101.0, 102.0),
        }
    }
    us3m = [("2025-01-02", 4.0)]

    # Unsynced -> fail closed when cash_yield="US3M".
    with pytest.raises(ValueError, match="total_return_required_for_cash_yield"):
        tr.simulate_portfolio_returns(
            dates,
            bars,
            {},
            [{"ETF_ZERO_DIV": 0.5}, {"ETF_ZERO_DIV": 0.5}],
            fill_convention="next_open",
            cash_yield="US3M",
            costs=tr.CostAssumptions(),
            us3m_fixings=us3m,
            coverage_by_symbol={},
        )

    # Partial coverage (ends 1 day early) -> fail closed.
    with pytest.raises(ValueError, match="total_return_required_for_cash_yield"):
        tr.simulate_portfolio_returns(
            dates,
            bars,
            {},
            [{"ETF_ZERO_DIV": 0.5}, {"ETF_ZERO_DIV": 0.5}],
            fill_convention="next_open",
            cash_yield="US3M",
            costs=tr.CostAssumptions(),
            us3m_fixings=us3m,
            coverage_by_symbol={
                "ETF_ZERO_DIV": tr.DividendCoverageWindow("2025-01-02", "2025-01-02")
            },
        )

    # Synced with ZERO dividends -> PASSES as verified `total_return`.
    res = tr.simulate_portfolio_returns(
        dates,
        bars,
        {},
        [{"ETF_ZERO_DIV": 0.5}, {"ETF_ZERO_DIV": 0.5}],
        fill_convention="next_open",
        cash_yield="US3M",
        costs=tr.CostAssumptions(),
        us3m_fixings=us3m,
        coverage_by_symbol={"ETF_ZERO_DIV": tr.DividendCoverageWindow("2025-01-01", "2025-01-05")},
    )
    assert res.return_basis == "total_return"

    # Weight guards: negative, > 1, sum > 1, NaN all raise (never clip).
    for bad_w in (
        {"ETF_ZERO_DIV": -0.01},
        {"ETF_ZERO_DIV": 1.01},
        {"ETF_ZERO_DIV": math.nan},
    ):
        with pytest.raises(ValueError, match="invalid weight"):
            tr.simulate_portfolio_returns(
                dates,
                bars,
                {},
                [bad_w, {"ETF_ZERO_DIV": 0.0}],
                fill_convention="next_open",
                cash_yield="none",
                costs=tr.CostAssumptions(),
            )


def test_sp500tr_cross_check_fixture_and_synthetic_shiller_tier() -> None:
    """Reconstructed SPY cumulative TR tracks `^SP500TR` reference within expense ratio + 20 bp/yr;
    pre-1993 Shiller TR carries explicit `synthetic_tr` data_tier tag."""
    # Build 2 years (504 trading days) of synthetic SPY price bars + quarterly cash dividends
    # vs a `^SP500TR` benchmark compounding at the exact same gross return + 9.45 bp/yr fee drag.
    start = date(2023, 1, 3)
    days: list[str] = []
    cur = start
    while len(days) < 504:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)

    spy_bars: list[Bar] = []
    spy_divs: dict[str, float] = {}
    sp500tr_ref: list[float] = [100.0]

    px = 400.0
    daily_gross = 0.00045  # ~12% gross annualized
    daily_fee_drag = 0.000945 / 252.0  # 9.45 bp/yr SPY expense ratio
    ex_indices = {60, 123, 186, 249, 312, 375, 438, 500}

    for i, d in enumerate(days):
        if i == 0:
            spy_bars.append(_bar(d, px, px))
            continue
        else:
            pass
        sp500tr_ref.append(sp500tr_ref[-1] * (1.0 + daily_gross))
        spy_tr_factor = 1.0 + daily_gross - daily_fee_drag
        if i in ex_indices:
            # 0.38% quarterly cash dividend (~1.52%/yr)
            div_cash = round(px * 0.0038, 4)
            spy_divs[d] = div_cash
            px = px * spy_tr_factor - div_cash
        else:
            px = px * spy_tr_factor
        spy_bars.append(_bar(d, px, px))

    reconstructed = tr.compute_cumulative_tr_index(spy_bars, spy_divs, base=100.0)
    years = (len(days) - 1) / 252.0
    cagr_spy_tr = (reconstructed[-1][1] / 100.0) ** (1.0 / years) - 1.0
    cagr_ref_tr = (sp500tr_ref[-1] / 100.0) ** (1.0 / years) - 1.0
    # Annualized tracking difference must stay well within expense ratio (9.45bp) + 20bp/yr.
    assert abs(cagr_ref_tr - cagr_spy_tr) <= 0.000945 + 0.0020
    # Price-only CAGR without dividends would lag by ~1.5%/yr!
    cagr_price_only = (spy_bars[-1].close / spy_bars[0].close) ** (1.0 / years) - 1.0
    assert (cagr_ref_tr - cagr_price_only) > 0.012

    # Pre-1993 synthetic Shiller TR strictly tagged `synthetic_tr`.
    pre93_bars = [
        Bar("1990-01-02", 359.69, 359.69, 359.69, 359.69, None),
        Bar("1990-01-03", 358.76, 358.76, 358.76, 358.76, None),
        Bar("1990-01-04", 355.67, 355.67, 355.67, 355.67, None),
    ]
    tier, synth_series = tr.build_synthetic_shiller_tr_index(
        pre93_bars,
        {"1990-01": 3.60},
        base=100.0,
    )
    assert tier == "synthetic_tr"
    assert len(synth_series) == 3
    assert synth_series[-1][1] > 100.0 * (355.67 / 359.69)


def test_unmatched_dividend_ex_date_duplicate_symbols_and_price_return_only() -> None:
    """Fail closed on unmatched dividends in simulation window, reject duplicate symbols,
    and ensure `price_return_only` never silently mixes partial dividends."""
    dates = ["2025-01-02", "2025-01-06"]
    bars = {
        "ETF_A": {
            "2025-01-02": _bar("2025-01-02", 100.0, 100.0),
            "2025-01-06": _bar("2025-01-06", 100.0, 100.0),
        }
    }
    cov = {"ETF_A": tr.DividendCoverageWindow("2025-01-02", "2025-01-06")}

    # Dividend on 2025-01-03 falls inside (2025-01-02, 2025-01-06] but absent from `dates`.
    with pytest.raises(ValueError, match="unmatched_dividend_ex_date.*2025-01-03"):
        tr.simulate_portfolio_returns(
            dates,
            bars,
            {"ETF_A": {"2025-01-03": 1.25}},
            [{"ETF_A": 1.0}, {"ETF_A": 1.0}],
            fill_convention="next_open",
            cash_yield="US3M",
            costs=tr.CostAssumptions(),
            us3m_fixings=[("2025-01-02", 4.0)],
            coverage_by_symbol=cov,
        )

    # Duplicate explicit symbols rejected.
    with pytest.raises(ValueError, match="must not contain duplicates"):
        tr.simulate_portfolio_returns(
            dates,
            bars,
            {},
            [{"ETF_A": 0.5}, {"ETF_A": 0.5}],
            fill_convention="next_open",
            cash_yield="none",
            costs=tr.CostAssumptions(),
            symbols=["ETF_A", "ETF_A"],
        )

    # Negative max_stale_calendar_days rejected even on 1-day window.
    with pytest.raises(ValueError, match="max_stale_calendar_days"):
        tr.simulate_portfolio_returns(
            ["2025-01-02"],
            {"ETF_A": {"2025-01-02": _bar("2025-01-02", 100.0, 100.0)}},
            {},
            [{"ETF_A": 0.5}],
            fill_convention="next_open",
            cash_yield="none",
            costs=tr.CostAssumptions(),
            max_stale_calendar_days=-1,
        )

    # Without coverage under cash_yield="none", return_basis="price_return_only" ignores
    # any partial dividend dict so price_return_only stays strictly dividend-free.
    res_pr = tr.simulate_portfolio_returns(
        ["2025-01-02", "2025-01-03", "2025-01-06"],
        {
            "ETF_A": {
                "2025-01-02": _bar("2025-01-02", 100.0, 100.0),
                "2025-01-03": _bar("2025-01-03", 100.0, 100.0),
                "2025-01-06": _bar("2025-01-06", 98.0, 98.0),
            }
        },
        {"ETF_A": {"2025-01-06": 2.0}},
        [{"ETF_A": 1.0}, {"ETF_A": 1.0}, {"ETF_A": 1.0}],
        fill_convention="next_open",
        cash_yield="none",
        costs=tr.CostAssumptions(),
        coverage_by_symbol={},
    )
    assert res_pr.return_basis == "price_return_only"
    assert abs(res_pr.days[2].r_stage_a - (-0.02)) < 1e-12


def test_advance_session_extraction_golden_repr_parity():
    """Pre-refactor golden repr(float) lock proving `advance_session` is bit-identical."""
    dates = ["2026-06-04", "2026-06-05", "2026-06-08", "2026-06-09", "2026-06-10"]
    bars_a = {
        "2026-06-04": Bar("2026-06-04", 100.0, 102.0, 99.0, 101.0, 1e6),
        "2026-06-05": Bar("2026-06-05", 101.5, 103.0, 100.5, 102.5, 1e6),
        "2026-06-08": Bar("2026-06-08", 100.8, 103.5, 100.2, 103.0, 1e6),
        "2026-06-09": Bar("2026-06-09", 103.2, 104.0, 101.0, 101.8, 1e6),
        "2026-06-10": Bar("2026-06-10", 102.0, 104.5, 101.5, 104.0, 1e6),
    }
    bars_b = {
        "2026-06-04": Bar("2026-06-04", 50.0, 51.0, 49.5, 50.5, 1e6),
        "2026-06-05": Bar("2026-06-05", 50.8, 52.0, 50.2, 51.2, 1e6),
        "2026-06-08": Bar("2026-06-08", 51.0, 51.8, 50.1, 50.4, 1e6),
        "2026-06-09": Bar("2026-06-09", 50.2, 51.5, 49.8, 51.1, 1e6),
        "2026-06-10": Bar("2026-06-10", 51.3, 52.5, 51.0, 52.0, 1e6),
    }
    bars = {"ETF_A": bars_a, "ETF_B": bars_b}
    divs = {"ETF_A": {"2026-06-08": 1.25}, "ETF_B": {}}
    cov = {
        "ETF_A": tr.DividendCoverageWindow("2026-06-01", "2026-06-30"),
        "ETF_B": tr.DividendCoverageWindow("2026-06-01", "2026-06-30"),
    }
    us3m = [("2026-06-04", 4.50), ("2026-06-05", 4.55), ("2026-06-08", 4.45), ("2026-06-09", 4.40)]
    targets = [
        {"ETF_A": 0.60, "ETF_B": 0.20},
        {"ETF_A": 0.40, "ETF_B": 0.40},
        {"ETF_A": 0.00, "ETF_B": 0.50},
        {"ETF_A": 0.70, "ETF_B": 0.10},
        {"ETF_A": 0.50, "ETF_B": 0.00},
    ]
    costs = tr.CostAssumptions(commission_bps=1.5, spread_bps=2.0, slippage_bps=3.0)

    res_open = tr.simulate_portfolio_returns(
        dates,
        bars,
        divs,
        targets,
        fill_convention="next_open",
        cash_yield="US3M",
        costs=costs,
        us3m_fixings=us3m,
        coverage_by_symbol=cov,
    )
    assert repr(res_open.final_equity_a) == "1.0339951734888642"
    assert repr(res_open.final_equity_b) == "1.0324077858910097"
    assert repr(res_open.total_turnover) == "2.8219504629772985"
    assert repr(res_open.total_cost_commission) == "0.00042329256944659467"
    assert repr(res_open.total_cost_spread) == "0.0002821950462977298"
    assert repr(res_open.total_cost_slippage) == "0.0008465851388931893"
    assert repr(res_open.days[2].r_stage_a) == "0.0006631598673063621"
    assert repr(res_open.days[2].r_stage_b) == "0.0004427115589933384"
    assert repr(res_open.days[4].close_weights["ETF_A"]) == "0.7031154689017916"

    # Direct step-by-step advance_session must match simulate_portfolio_returns byte for byte.
    ctx = tr.prepare_accounting_context(
        dates,
        bars,
        divs,
        fill_convention="next_open",
        cash_yield="US3M",
        costs=costs,
        us3m_fixings=us3m,
        coverage_by_symbol=cov,
    )
    state, day0 = tr.init_portfolio_state(ctx)
    stepped = [day0]
    for i in range(1, len(dates)):
        state, rec = tr.advance_session(state, dates[i - 1], dates[i], targets[i - 1], ctx)
        stepped.append(rec)
    assert tuple(stepped) == res_open.days
    assert repr(state.equity_a) == repr(res_open.final_equity_a)
    assert repr(state.equity_b) == repr(res_open.final_equity_b)

    res_close = tr.simulate_portfolio_returns(
        dates,
        bars,
        divs,
        targets,
        fill_convention="next_close",
        cash_yield="none",
        costs=costs,
        coverage_by_symbol=None,
    )
    assert repr(res_close.final_equity_a) == "1.0095094135267375"
    assert repr(res_close.final_equity_b) == "1.0079610051592172"
    assert repr(res_close.total_turnover) == "2.8002903961523957"
    assert repr(res_close.days[2].r_stage_a) == "-0.00019817073170735888"
    assert repr(res_close.days[2].r_stage_b) == "-0.0004215435037505992"

    # Explicit required_return_basis="total_return" fails closed when coverage is missing.
    with pytest.raises(ValueError, match="total_return_coverage_missing"):
        tr.prepare_accounting_context(
            dates,
            bars,
            divs,
            fill_convention="next_close",
            cash_yield="none",
            costs=costs,
            coverage_by_symbol=None,
            required_return_basis="total_return",
        )

    # Unsorted bars rejected in compute_cumulative_tr_index.
    with pytest.raises(ValueError, match="strictly ascending"):
        tr.compute_cumulative_tr_index([bars_a["2026-06-05"], bars_a["2026-06-04"]], {})

    # cash_yield="US3M" + required_return_basis="price_return_only" rejected even when covered.
    with pytest.raises(ValueError, match="total_return_required_for_cash_yield"):
        tr.prepare_accounting_context(
            dates,
            bars,
            divs,
            fill_convention="next_open",
            cash_yield="US3M",
            costs=costs,
            us3m_fixings=us3m,
            coverage_by_symbol=cov,
            required_return_basis="price_return_only",
        )

    # Single-day window (len(dates) == 1) with empty or stale US3M fixings MUST fail closed.
    with pytest.raises(ValueError, match="us3m_fixing_stale_or_missing"):
        tr.prepare_accounting_context(
            [dates[0]],
            bars,
            divs,
            fill_convention="next_open",
            cash_yield="US3M",
            costs=costs,
            us3m_fixings=(),
            coverage_by_symbol=cov,
        )
    with pytest.raises(ValueError, match="us3m_fixing_stale_or_missing"):
        tr.prepare_accounting_context(
            [dates[0]],
            bars,
            divs,
            fill_convention="next_open",
            cash_yield="US3M",
            costs=costs,
            us3m_fixings=[("2026-05-20", 4.5)],
            coverage_by_symbol=cov,
        )
