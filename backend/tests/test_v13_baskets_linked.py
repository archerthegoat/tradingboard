"""Regression tests verifying custom baskets preserve early history via `market.linked_basket`."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.data import baskets as data_baskets
from app.domain import edgar_facts as ef
from app.domain import market
from app.domain.bars import Bar


def _trading_days(count: int, *, start: str = "2026-01-02") -> list[str]:
    out: list[str] = []
    cur = date.fromisoformat(start)
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _bars(days: list[str], closes: list[float]) -> list[Bar]:
    return [Bar(d, c, c, c, c, 1_000_000) for d, c in zip(days, closes, strict=True)]


def test_non_mem_custom_basket_preserves_early_history_via_linked_basket() -> None:
    """A non-MEM custom basket with a late-joining constituent must keep pre-IPO history."""
    days = _trading_days(30, start="2026-01-02")
    early_a = _bars(days, [100.0 + i for i in range(30)])
    early_b = _bars(days, [50.0 + 0.5 * i for i in range(30)])
    late_c = _bars(days[20:], [25.0 + 1.0 * i for i in range(10)])

    member_bars = {
        "SYN_A": early_a,
        "SYN_B": early_b,
        "SYN_LATE": late_c,
    }
    built = data_baskets.build_basket_series(
        "SYN_THEME",
        ("SYN_A", "SYN_B", "SYN_LATE"),
        member_bars,
        {},
    )

    expected = market.linked_basket(
        [
            [(b.date, b.close) for b in early_a],
            [(b.date, b.close) for b in early_b],
            [(b.date, b.close) for b in late_c],
        ]
    )
    assert built.weighting_mode == "equal_weight_fallback"
    assert len(built.bars) == 30
    assert built.bars[0].date == days[0]
    assert built.bars[-1].date == days[-1]
    assert built.bars[0].close == pytest.approx(100.0)
    assert [b.date for b in built.bars] == [d for d, _ in expected]
    for actual_bar, (_, exp_close) in zip(built.bars, expected, strict=True):
        assert actual_bar.close == pytest.approx(exp_close, rel=1e-9)
        assert actual_bar.open == actual_bar.close
        assert actual_bar.high == actual_bar.close
        assert actual_bar.low == actual_bar.close


def test_non_mem_basket_short_cw_tail_falls_back_to_full_linked_history() -> None:
    """Short Capped-CW tail after a late IPO must fall back to full linked EW history."""
    days = _trading_days(40, start="2026-01-02")
    early_a = _bars(days, [100.0 + 0.5 * i for i in range(40)])
    early_b = _bars(days, [80.0 + 0.4 * i for i in range(40)])
    late_c = _bars(days[30:], [40.0 + 0.8 * i for i in range(10)])

    facts = {
        sym: [
            ef.FinancialFact(
                symbol=sym,
                cik="0000000001",
                concept=ef.COVER_PAGE_SHARES_CONCEPT,
                unit="shares",
                start_date="",
                end_date=days[30],
                value=100_000_000.0,
                filed=days[31],
                form="10-Q",
                accn=f"accn-{sym}",
                taxonomy="dei",
            )
        ]
        for sym in ("SYN_A", "SYN_B", "SYN_LATE")
    }

    built = data_baskets.build_basket_series(
        "SYN_QUANTUM",
        ("SYN_A", "SYN_B", "SYN_LATE"),
        {"SYN_A": early_a, "SYN_B": early_b, "SYN_LATE": late_c},
        facts,
        min_capped_cw_bars=20,
    )
    assert built.weighting_mode == "equal_weight_fallback"
    assert len(built.bars) == 40
    assert built.bars[0].date == days[0]
    assert built.bars[-1].date == days[-1]


def test_non_mem_linked_basket_as_of_cutoff_has_no_lookahead() -> None:
    """Truncating at an `as_of` prior to a late listing matches omitting that member entirely."""
    days = _trading_days(30, start="2026-01-02")
    cutoff = days[14]
    early_a = _bars(days, [100.0 + i for i in range(30)])
    early_b = _bars(days, [50.0 + 0.5 * i for i in range(30)])
    late_c = _bars(days[20:], [25.0 + 2.0 * i for i in range(10)])

    with_late = data_baskets.build_basket_series(
        "SYN_PIT",
        ("SYN_A", "SYN_B", "SYN_LATE"),
        {"SYN_A": early_a, "SYN_B": early_b, "SYN_LATE": late_c},
        {},
        as_of=cutoff,
    )
    without_late = data_baskets.build_basket_series(
        "SYN_PIT",
        ("SYN_A", "SYN_B"),
        {"SYN_A": early_a, "SYN_B": early_b},
        {},
        as_of=cutoff,
    )
    assert len(with_late.bars) == 15
    assert [(b.date, b.close) for b in with_late.bars] == [
        (b.date, b.close) for b in without_late.bars
    ]


def _cover_shares_fact(
    symbol: str, end_date: str, filed: str, shares: float = 1e8
) -> ef.FinancialFact:
    return ef.FinancialFact(
        symbol=symbol,
        cik="0000000001",
        concept=ef.COVER_PAGE_SHARES_CONCEPT,
        unit="shares",
        start_date="",
        end_date=end_date,
        value=shares,
        filed=filed,
        form="10-Q",
        accn=f"accn-{symbol}-{filed}",
        taxonomy="dei",
    )


def test_early_stopped_member_with_short_cw_tail_falls_back_to_live_ew() -> None:
    """One member stopping at day 9 must NOT shrink `min_needed` and admit a 19-bar CW tail."""
    days = _trading_days(300, start="2025-01-02")
    a = _bars(days, [100.0 + 0.1 * i for i in range(300)])
    b = _bars(days, [80.0 + 0.08 * i for i in range(300)])
    c = _bars(days, [60.0 + 0.05 * i for i in range(300)])
    d_early = _bars(days[:10], [40.0 + 0.2 * i for i in range(10)])

    facts = {
        sym: [_cover_shares_fact(sym, days[280], days[281])] for sym in ("SYN_A", "SYN_B", "SYN_C")
    }
    built = data_baskets.build_basket_series(
        "SYN_SHORT_TAIL",
        ("SYN_A", "SYN_B", "SYN_C", "SYN_D"),
        {"SYN_A": a, "SYN_B": b, "SYN_C": c, "SYN_D": d_early},
        facts,
    )
    assert built.weighting_mode == "equal_weight_fallback"
    assert len(built.bars) == 300
    assert built.bars[0].date == days[0]
    assert built.bars[-1].date == days[-1]


def test_early_stopped_member_with_stale_cw_tail_falls_back_to_live_ew() -> None:
    """One member stopping at day 9 must NOT drag `fresh_floor` back and admit stale CW bars."""
    days = _trading_days(300, start="2025-01-02")
    a = _bars(days, [100.0 + 0.1 * i for i in range(300)])
    b = _bars(days, [80.0 + 0.08 * i for i in range(300)])
    c = _bars(days, [60.0 + 0.05 * i for i in range(300)])
    d_early = _bars(days[:10], [40.0 + 0.2 * i for i in range(10)])

    facts = {
        sym: [_cover_shares_fact(sym, days[0], days[1])] for sym in ("SYN_A", "SYN_B", "SYN_C")
    }
    # Force an early-terminated Capped-CW segment via short fact staleness (expires after ~150d).
    # Even when the CW segment ends well after day 9, it must NOT beat live 300-bar EW history.
    built_short_window = data_baskets.build_basket_series(
        "SYN_STALE_TAIL",
        ("SYN_A", "SYN_B", "SYN_C", "SYN_D"),
        {"SYN_A": a, "SYN_B": b, "SYN_C": c, "SYN_D": d_early},
        facts,
        as_of=days[299],
    )
    # Check staleness explicitly: truncate facts so latest CW segment stops at days[150].
    a_bars = a
    b_bars = b
    c_bars = c
    mcaps_override = {
        sym: {days[i]: 1e10 for i in range(151)} for sym in ("SYN_A", "SYN_B", "SYN_C")
    }
    cw_stale = data_baskets.domain_baskets.capped_cw_series(
        {"SYN_A": a_bars, "SYN_B": b_bars, "SYN_C": c_bars, "SYN_D": d_early},
        mcaps_override,
        used_total_mcap_fallback=True,
    )
    assert cw_stale.points
    # Capped-CW uses lagged MCap(t-1), so facts ending at days[150] yield last CW bar on days[151].
    assert cw_stale.points[-1].date <= days[151]
    assert built_short_window.bars[-1].date == days[-1]

    # Patch `daily_pit_mcap_series` so the real `build_basket_series` path receives a 151-bar
    # CW segment ending at days[150] while EW runs to days[299] (7-month-stale CW tail).
    orig = data_baskets.domain_baskets.daily_pit_mcap_series
    try:
        data_baskets.domain_baskets.daily_pit_mcap_series = (  # type: ignore[assignment]
            lambda bars, f, as_of=None: {b.date: 1e10 for b in bars if b.date <= days[150]}
        )
        built_stale = data_baskets.build_basket_series(
            "SYN_STALE_TAIL",
            ("SYN_A", "SYN_B", "SYN_C", "SYN_D"),
            {"SYN_A": a, "SYN_B": b, "SYN_C": c, "SYN_D": d_early},
            facts,
            min_capped_cw_bars=50,
        )
    finally:
        data_baskets.domain_baskets.daily_pit_mcap_series = orig  # type: ignore[assignment]
    assert built_stale.weighting_mode == "equal_weight_fallback"
    assert len(built_stale.bars) == 300
    assert built_stale.bars[-1].date == days[-1]


def test_empty_single_member_and_disjoint_dates_coverage() -> None:
    """0- and 1-member baskets return empty + incomplete; disjoint dates stay incomplete."""
    days = _trading_days(20, start="2026-01-02")
    empty_built = data_baskets.build_basket_series("SYN_EMPTY", (), {}, {})
    assert empty_built.bars == []
    assert empty_built.data_incomplete is True
    assert empty_built.coverage_status == "data_incomplete"

    single_built = data_baskets.build_basket_series(
        "SYN_ONE",
        ("SYN_A",),
        {"SYN_A": _bars(days, [100.0 + i for i in range(20)])},
        {},
    )
    assert single_built.bars == []
    assert single_built.data_incomplete is True
    assert single_built.coverage_status == "data_incomplete"

    disjoint_built = data_baskets.build_basket_series(
        "SYN_DISJOINT",
        ("SYN_A", "SYN_B"),
        {
            "SYN_A": _bars(days[:5], [100.0 + i for i in range(5)]),
            "SYN_B": _bars(days[10:15], [50.0 + i for i in range(5)]),
        },
        {},
    )
    assert disjoint_built.weighting_mode == "equal_weight_fallback"
    assert len(disjoint_built.bars) == 9
    assert disjoint_built.data_incomplete is True
    assert disjoint_built.coverage_status == "data_incomplete"
