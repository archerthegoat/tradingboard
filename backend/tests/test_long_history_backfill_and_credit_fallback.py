"""Offline tests for Slice 2 (v3.0-p9): zero-splice pre-2010 macro/index backfill,
daily-refresh pre-2010 preservation, causal T+1 BAA10Y credit fallback, and DOTCOM_2000 crisis."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.actions import backfill, massive_refresh, refresh
from app.data import fred, store
from app.db import connect
from app.domain import events as ev
from app.domain import events_validation as ev_val
from app.domain.bars import Bar

NOW = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)


def _weekdays(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def test_backfill_bars_prepend_overlap_guard_volume_none_and_idempotency():
    conn = connect(":memory:")
    try:
        store.upsert_instrument(conn, "SPX", "index", "S&P 500")
        store.upsert_instrument(conn, "NDX", "index", "Nasdaq 100")
        store.upsert_instrument(conn, "US10Y", "rate", "10Y Yield")

        # Seed existing 2010+ bars
        post_days = _weekdays(date(2010, 1, 4), 10)
        pre_days = _weekdays(date(2009, 12, 1), 15)
        store.upsert_bars(
            conn,
            "SPX",
            [
                Bar(d, 1100.0 + i, 1105.0 + i, 1095.0 + i, 1100.0 + i, 1e9)
                for i, d in enumerate(post_days)
            ],
            "fmp",
            "t0",
        )
        store.upsert_bars(
            conn,
            "US10Y",
            [Bar(d, 3.80, 3.80, 3.80, 3.80, None) for d in post_days],
            "fred",
            "t0",
        )
        conn.commit()

        # 1. Scale break (> 0.3%) MUST reject with ZERO rows written.
        bad_bars = [Bar(d, 1000.0, 1000.0, 1000.0, 1000.0, None) for d in pre_days] + [
            Bar(d, 1150.0 + i, 1150.0 + i, 1150.0 + i, 1150.0 + i, None)
            for i, d in enumerate(post_days[:6])
        ]
        res_bad = backfill.backfill_bars_prepend(conn, "SPX", bad_bars, "fmp", "t1")
        assert res_bad.status == "failed"
        assert "容差" in (res_bad.message or "")
        assert store.get_bars(conn, "SPX")[0].date == post_days[0]

        # 2. Insufficient overlap (< 5 days) MUST reject with ZERO rows written.
        short_overlap = [Bar(d, 1050.0, 1050.0, 1050.0, 1050.0, None) for d in pre_days] + [
            Bar(d, 1100.0 + i, 1100.0 + i, 1100.0 + i, 1100.0 + i, None)
            for i, d in enumerate(post_days[:3])
        ]
        res_short = backfill.backfill_bars_prepend(conn, "SPX", short_overlap, "fmp", "t1")
        assert res_short.status == "failed"
        assert "重叠校验样本不足" in (res_short.message or "")
        assert store.get_bars(conn, "SPX")[0].date == post_days[0]

        # 3. Clean overlap MUST strictly prepend < existing_min and NEVER overwrite >= existing_min
        #    or inject weekend/extra dates inside the post-2010 window.
        good_bars = (
            [Bar(d, 1050.0, 1055.0, 1045.0, 1050.0, 5e8) for d in pre_days]
            + [
                Bar("2010-01-09", 9999.0, 9999.0, 9999.0, 9999.0, None)
            ]  # Saturday inside post window
            + [
                Bar(d, 1100.0 + i, 1100.0 + i, 1100.0 + i, 1100.0 + i, 123.0)
                for i, d in enumerate(post_days[:6])
            ]
        )
        res_ok = backfill.backfill_bars_prepend(conn, "SPX", good_bars, "fmp", "t1")
        assert res_ok.status == "updated"
        assert res_ok.new_bars == len(pre_days)
        all_spx = store.get_bars(conn, "SPX")
        assert all_spx[0].date == pre_days[0]
        assert len(all_spx) == len(pre_days) + len(post_days)
        assert all(b.date != "2010-01-09" for b in all_spx)
        # Existing 2010 bar volume (1e9) must remain untouched (not overwritten by 123.0)
        jan4 = next(b for b in all_spx if b.date == post_days[0])
        assert jan4.volume == 1e9

        # Repeat run is idempotent -> unchanged
        res_dup = backfill.backfill_bars_prepend(conn, "SPX", good_bars, "fmp", "t2")
        assert res_dup.status == "unchanged"
        assert res_dup.new_bars == 0

        # 4. FRED close-only flat bars MUST store volume=None (never 0) and respect rate tolerance.
        fred_pts = [(d, 3.75) for d in pre_days] + [(d, 3.81) for d in post_days[:6]]
        flat_bars = backfill._fred_points_to_flat_bars(fred_pts, is_rate=True)
        assert all(b.volume is None for b in flat_bars)
        res_rate = backfill.backfill_bars_prepend(
            conn, "US10Y", flat_bars, "fred", "t1", is_rate=True
        )
        assert res_rate.status == "updated"
        assert res_rate.new_bars == len(pre_days)
        assert store.get_bars(conn, "US10Y")[0].volume is None
    finally:
        conn.close()


def test_backfill_series_prepend_preserves_cnbc_us2y_tail_and_csv_dir_import(tmp_path: Path):
    conn = connect(":memory:")
    try:
        post_days = _weekdays(date(2010, 1, 4), 8)
        pre_days = _weekdays(date(2009, 12, 1), 10)

        # Seed existing US2Y with CNBC T+0 tail on last day
        store.upsert_series(conn, "US2Y", [(d, 1.05) for d in post_days[:-1]], "fred", "t0")
        store.upsert_series(conn, "US2Y", [(post_days[-1], 1.09)], "cnbc", "t0")
        conn.commit()

        fred_pts = [(d, 0.90) for d in pre_days] + [(d, 1.05) for d in post_days]
        res = backfill.backfill_series_prepend(conn, "US2Y", fred_pts, "fred", "t1")
        assert res.status == "updated"
        assert res.new_bars == len(pre_days)
        rows = list(
            conn.execute(
                "SELECT date, value, source FROM series_points WHERE series = 'US2Y' ORDER BY date"
            )
        )
        assert rows[0]["date"] == pre_days[0]
        assert rows[-1]["date"] == post_days[-1]
        assert rows[-1]["source"] == "cnbc"
        assert rows[-1]["value"] == pytest.approx(1.09)

        # CSV directory read-only prepend for QQQ
        store.upsert_instrument(conn, "QQQ", "etf", "Invesco QQQ")
        store.upsert_bars(
            conn,
            "QQQ",
            [Bar(d, 46.0, 46.5, 45.5, 46.0, 1e7) for d in post_days],
            "fmp",
            "t0",
        )
        conn.commit()
        csv_lines = ["Date,Open,High,Low,Close,Volume"]
        for d in pre_days:
            csv_lines.append(f"{d},44.0,44.5,43.5,44.0,")
        for d in post_days[:6]:
            csv_lines.append(f"{d},46.0,46.5,45.5,46.0,10000000")
        (tmp_path / "QQQ.csv").write_text("\n".join(csv_lines) + "\n", encoding="utf-8")

        csv_res = backfill.backfill_csv_dir(conn, tmp_path, NOW)
        assert len(csv_res) == 1
        assert csv_res[0].symbol == "QQQ"
        assert csv_res[0].status == "updated"
        assert csv_res[0].new_bars == len(pre_days)
        qqq_bars = store.get_bars(conn, "QQQ")
        assert qqq_bars[0].date == pre_days[0]
        assert qqq_bars[0].volume is None  # blank CSV volume stays None, never 0
    finally:
        conn.close()


def test_daily_fred_macro_refresh_force_preserves_pre_2010_backfilled_bars():
    """Calling `_refresh_fred_macro_bar(..., force=True)` must NOT wipe pre-2010 bars."""
    conn = connect(":memory:")
    try:
        store.upsert_instrument(conn, "US10Y", "rate", "10Y Yield")
        pre_days = _weekdays(date(1995, 1, 2), 5)
        post_days = _weekdays(date(2010, 1, 4), 5)
        store.upsert_bars(
            conn,
            "US10Y",
            [Bar(d, 7.5, 7.5, 7.5, 7.5, None) for d in pre_days],
            "fred",
            "t0",
        )
        store.upsert_bars(
            conn,
            "US10Y",
            [Bar(d, 3.8, 3.8, 3.8, 3.8, None) for d in post_days],
            "cnbc",
            "t0",
        )
        conn.commit()

        csv_body = "observation_date,DGS10\n" + "\n".join(f"{d},3.85" for d in post_days) + "\n"

        def handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=csv_body)

        with httpx.Client(base_url=fred.BASE_URL, transport=httpx.MockTransport(handler)) as http:
            res = massive_refresh._refresh_fred_macro_bar(
                conn, http, "US10Y", NOW, NOW.isoformat(), force=True
            )
        assert res.status != "failed"
        stored = store.get_bars(conn, "US10Y")
        assert stored[0].date == pre_days[0]
        assert len(stored) == len(pre_days) + len(post_days)
        assert next(b for b in stored if b.date == post_days[0]).close == pytest.approx(3.85)
    finally:
        conn.close()


def test_baa10y_credit_fallback_is_strictly_t1_causal_and_preserves_post_2010_states():
    """Pre-2010 BAA10Y credit fallback must apply T+1 availability shift, 5d staleness cap,
    two-state {normal, high} mapping at 2.75%, and never modify already-known credit states."""
    credit_hist = [
        ("2008-10-03", "unknown"),  # Friday — Friday obs 3.50% is NOT available until Monday!
        ("2008-10-06", "unknown"),  # Monday — Friday obs 3.50% becomes available (>= 2.75 -> high)
        ("2008-10-15", "unknown"),  # 9 days after Monday avail -> stale (> 5d -> unknown)
        (
            "2010-06-01",
            "normal",
        ),  # Post-2010 known state -> MUST NOT be overwritten even if BAA10Y>=2.75
    ]
    baa10y = [
        ("2008-10-02", 2.40),  # Thu -> avail Fri 2008-10-03 (< 2.75 -> normal)
        ("2008-10-03", 3.50),  # Fri -> avail Mon 2008-10-06 (>= 2.75 -> high)
        (
            "2010-05-31",
            4.10,
        ),  # Mon -> avail Tue 2010-06-01 (ignored because credit already normal!)
    ]
    filled = ev.fill_credit_channel_with_baa10y(credit_hist, baa10y, avail_rule="t1")
    assert filled == [
        ("2008-10-03", "normal"),
        ("2008-10-06", "high"),
        ("2008-10-15", "unknown"),
        ("2010-06-01", "normal"),
    ]
    assert any(name == "DOTCOM_2000" for name, _, _ in ev_val.CRISIS_WINDOWS)
    assert fred.SPECS["US2Y"].history_start == "1986-01-01"
    assert fred.SPECS["REAL10Y"].history_start == "2003-01-02"
    assert "NDX" not in fred.MACRO_BAR_SERIES
    assert {"SPX", "NDX", "DJI", "RUT", "VIX", "US10Y", "US3M"} <= refresh._NON_SPLIT_BAR_SYMBOLS
