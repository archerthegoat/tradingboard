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
