"""Tests for Migration #19 `dividends`/`dividend_coverage`, Yahoo `events=div,split`,
and atomic split-heal resync / Massive split-heal invalidation (v3.3-p1b)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.actions import massive_refresh, refresh
from app.data import massive, store, yahoo
from app.db import MIGRATIONS, connect
from app.domain.bars import Bar

NOW = datetime(2026, 11, 5, 22, 0, tzinfo=UTC)


def _fast_limiter() -> yahoo.YahooRateLimiter:
    return yahoo.YahooRateLimiter(
        rate_per_sec=100_000.0, jitter_fraction=0.0, sleeper=lambda _: None
    )


def _epoch(day: str, hour_utc: int = 14) -> int:
    return int(datetime.fromisoformat(f"{day}T{hour_utc:02d}:30:00+00:00").timestamp())


def _chart_payload(
    rows: list[tuple[str, float, float, float, float, int | None]],
    *,
    symbol: str = "ETF_BROAD",
    tz: str = "America/New_York",
    splits: dict[str, dict[str, object]] | None = None,
    dividends: dict[str, dict[str, object]] | None = None,
) -> dict[str, object]:
    events: dict[str, object] = {}
    if splits is not None:
        events["splits"] = splits
    else:
        pass
    if dividends is not None:
        events["dividends"] = dividends
    else:
        pass
    item: dict[str, object] = {
        "meta": {"symbol": symbol, "exchangeTimezoneName": tz},
        "timestamp": [_epoch(r[0]) for r in rows],
        "indicators": {
            "quote": [
                {
                    "open": [r[1] for r in rows],
                    "high": [r[2] for r in rows],
                    "low": [r[3] for r in rows],
                    "close": [r[4] for r in rows],
                    "volume": [r[5] for r in rows],
                }
            ]
        },
    }
    if events:
        item["events"] = events
    else:
        pass
    return {"chart": {"result": [item], "error": None}}


@pytest.fixture
def conn(tmp_path: Path):
    c = connect(tmp_path / "dividends.sqlite")
    try:
        yield c
    finally:
        c.close()


def test_migration_19_schema_constraints_and_plain_insert_pk_collision(conn: sqlite3.Connection):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"dividends", "dividend_coverage"} <= tables

    # CHECK constraints reject non-positive dividend and inverted coverage range.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO dividends VALUES ('ETF_BROAD', '2026-03-20', 0.0, 'yahoo', 't')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO dividend_coverage VALUES "
            "('ETF_BROAD', '2026-06-01', '2026-03-01', 'yahoo', 't')"
        )

    # Plain INSERT (not OR REPLACE) raises IntegrityError on duplicate ex_date input.
    with pytest.raises(sqlite3.IntegrityError):
        store.replace_dividends(
            conn,
            "ETF_BROAD",
            "2026-01-01",
            "2026-12-31",
            [("2026-03-20", 1.25), ("2026-03-20", 0.50)],
            "yahoo",
            "2026-11-05T22:00:00+00:00",
        )


def test_yahoo_parse_split_basis_same_day_dividends_and_timezone(caplog):
    """Recorded-shape Yahoo v8 payload: same-day regular + special dividends summed and logged,
    timestamps mapped in exchange timezone, and zero-dividend valid responses return ok=True."""
    ts_reg = _epoch("2024-12-20", hour_utc=14)
    ts_spec = ts_reg + 60  # distinct key, same NYSE calendar ex-date
    payload = _chart_payload(
        [
            ("2024-10-10", 26.5, 27.0, 26.2, 26.8, 1_500_000),
            ("2024-12-20", 27.1, 27.5, 26.9, 27.3, 2_000_000),
        ],
        symbol="ETF_SPLIT_DEMO",
        splits={
            str(_epoch("2024-10-10")): {
                "date": _epoch("2024-10-10"),
                "numerator": 3,
                "denominator": 1,
            }
        },
        dividends={
            str(ts_reg): {"date": ts_reg, "amount": 0.2545},
            str(ts_spec): {"date": ts_spec, "amount": 0.0500},
        },
    )
    with caplog.at_level("INFO"):
        bars, splits, divs, ok = yahoo.parse_chart_with_events(payload)

    assert ok is True
    assert len(bars) == 2
    assert len(splits) == 1 and splits[0].ratio == 3.0
    assert len(divs) == 1
    assert divs[0].ex_date == "2024-12-20"
    assert abs(divs[0].cash_amount - 0.3045) < 1e-12
    assert divs[0].raw_count == 2
    assert "2 dividend entries on 2024-12-20" in caplog.text

    # Zero dividends on valid 200 payload still marks ok=True (distinct from 404/empty).
    zero_payload = _chart_payload([("2024-12-20", 100.0, 101.0, 99.0, 100.5, 10_000)])
    _, _, zero_divs, zero_ok = yahoo.parse_chart_with_events(zero_payload)
    assert zero_ok is True
    assert zero_divs == []


def test_404_and_429_never_write_dividend_coverage_and_are_non_blocking(conn: sqlite3.Connection):
    store.upsert_instrument(conn, "ETF_A", "etf", "ETF A")
    store.upsert_instrument(conn, "ETF_B", "etf", "ETF B")
    for sym in ("ETF_A", "ETF_B"):
        store.upsert_bars(
            conn,
            sym,
            [
                Bar("2026-11-03", 100.0, 101.0, 99.0, 100.5, 1000.0),
                Bar("2026-11-04", 100.5, 102.0, 100.0, 101.5, 1000.0),
            ],
            "massive",
            "t",
        )
    conn.commit()

    def handler(req: httpx.Request) -> httpx.Response:
        if "ETF_A" in req.url.path:
            return httpx.Response(404)
        else:
            return httpx.Response(429)

    http = httpx.Client(base_url=yahoo.BASE_URL, transport=httpx.MockTransport(handler))
    res = refresh.refresh_dividends(
        conn,
        http,
        ["ETF_A", "ETF_B"],
        NOW,
        limiter=_fast_limiter(),
        backoff_seconds=(),
    )
    assert len(res) == 2
    assert all(r.status == "failed" and r.non_blocking is True for r in res)
    assert not refresh.has_blocking_failure(res)
    assert store.get_dividend_coverage(conn, "ETF_A") is None
    assert store.get_dividend_coverage(conn, "ETF_B") is None


def test_yahoo_split_heal_atomically_replaces_bars_and_dividends(conn: sqlite3.Connection):
    """When Yahoo detects a 2:1 split, `_yahoo_refresh_one` replaces bars + dividends + coverage
    in one transaction using the same `events=div,split` payload."""
    store.upsert_instrument(conn, "ETF_SPLIT", "etf", "Split ETF")
    # Pre-split stored bars (2x scale) + stale pre-split dividend ($2.00).
    store.upsert_bars(
        conn,
        "ETF_SPLIT",
        [
            Bar("2026-11-02", 200.0, 202.0, 198.0, 200.0, 1000.0),
            Bar("2026-11-03", 202.0, 204.0, 200.0, 202.0, 1000.0),
        ],
        "yahoo",
        "2026-11-03T22:00:00+00:00",
    )
    store.mark_full_history(conn, "ETF_SPLIT", "2026-11-03T22:00:00+00:00")
    store.replace_dividends(
        conn,
        "ETF_SPLIT",
        "2026-11-02",
        "2026-11-03",
        [("2026-11-02", 2.00)],
        "yahoo",
        "2026-11-03T22:00:00+00:00",
    )
    conn.commit()

    # Post-split Yahoo response (1x scale bars, 2:1 split on 2026-11-04, post-split div $1.00).
    post_split_payload = _chart_payload(
        [
            ("2026-11-02", 100.0, 101.0, 99.0, 100.0, 2000),
            ("2026-11-03", 101.0, 102.0, 100.0, 101.0, 2000),
            ("2026-11-04", 101.5, 103.0, 101.0, 102.0, 2500),
        ],
        symbol="ETF_SPLIT",
        splits={
            str(_epoch("2026-11-04")): {
                "date": _epoch("2026-11-04"),
                "numerator": 2,
                "denominator": 1,
            }
        },
        dividends={
            str(_epoch("2026-11-02")): {"date": _epoch("2026-11-02"), "amount": 1.00},
        },
    )
    seen_events: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_events.append(req.url.params.get("events", ""))
        return httpx.Response(200, json=post_split_payload)

    http = httpx.Client(base_url=yahoo.BASE_URL, transport=httpx.MockTransport(handler))
    res, _ = refresh._yahoo_refresh_one(
        conn,
        http,
        "ETF_SPLIT",
        NOW,
        limiter=_fast_limiter(),
        backoff_seconds=(),
    )
    assert res.status == "revised"
    assert "拆股自愈" in (res.message or "")
    assert all(ev == "div,split" for ev in seen_events)

    bars = store.get_bars(conn, "ETF_SPLIT")
    assert bars[0].close == 100.0
    assert store.get_dividends(conn, "ETF_SPLIT") == [("2026-11-02", 1.0)]
    assert store.get_dividend_coverage(conn, "ETF_SPLIT") == (
        "2026-11-02",
        "2026-11-04",
        "yahoo",
    )


def test_massive_split_heal_invalidates_stale_presplit_dividends(
    conn: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
):
    """Massive split-healing must atomically clear pre-split dividends & coverage."""
    store.upsert_instrument(conn, "ETF_MSPLIT", "etf", "Massive Split ETF")
    stored_bars = [
        Bar("2026-11-02", 200.0, 202.0, 198.0, 200.0, 1000.0),
        Bar("2026-11-03", 202.0, 204.0, 200.0, 202.0, 1000.0),
    ]
    store.upsert_bars(conn, "ETF_MSPLIT", stored_bars, "massive", "2026-11-03T22:00:00+00:00")
    store.replace_dividends(
        conn,
        "ETF_MSPLIT",
        "2026-11-02",
        "2026-11-03",
        [("2026-11-02", 2.00)],
        "yahoo",
        "2026-11-03T22:00:00+00:00",
    )
    conn.commit()

    monkeypatch.setattr(
        massive,
        "fetch_splits",
        lambda *a, **k: [yahoo.SplitEvent("2026-11-04", 2.0, 1.0, 2.0)],
    )
    post_split_bars = [
        Bar("2026-11-02", 100.0, 101.0, 99.0, 100.0, 2000.0),
        Bar("2026-11-03", 101.0, 102.0, 100.0, 101.0, 2000.0),
        Bar("2026-11-04", 101.5, 103.0, 101.0, 102.0, 2500.0),
    ]
    monkeypatch.setattr(
        massive,
        "fetch_ticker_daily",
        lambda *a, **k: post_split_bars,
    )
    dummy_http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    res = massive_refresh._apply_massive_stock_bars(
        conn,
        dummy_http,
        "ETF_MSPLIT",
        post_split_bars,
        {b.date: b for b in stored_bars},
        "2026-11-04",
        NOW,
        "2026-11-05T22:00:00+00:00",
        stock_limiter=None,
        sleeper=lambda _: None,
    )
    assert res.status == "revised"
    assert store.get_dividends(conn, "ETF_MSPLIT") == []
    assert store.get_dividend_coverage(conn, "ETF_MSPLIT") is None


def test_contiguous_coverage_guard_and_refresh_dividends_full_fallback(conn: sqlite3.Connection):
    store.upsert_instrument(conn, "ETF_CONT", "etf", "Contiguous ETF")
    store.upsert_bars(
        conn,
        "ETF_CONT",
        [
            Bar("2026-01-02", 100.0, 101.0, 99.0, 100.0, 1000.0),
            Bar("2026-01-05", 100.5, 102.0, 100.0, 101.0, 1000.0),
            Bar("2026-11-04", 110.0, 111.0, 109.0, 110.5, 1000.0),
        ],
        "massive",
        "t",
    )
    store.replace_dividends(
        conn,
        "ETF_CONT",
        "2026-01-02",
        "2026-01-05",
        [("2026-01-05", 0.50)],
        "yahoo",
        "t",
    )
    conn.commit()

    # Disjoint range raises ValueError (never merges across gap).
    with pytest.raises(ValueError, match="non_contiguous_dividend_coverage_gap"):
        store.replace_dividends_in_range(
            conn,
            "ETF_CONT",
            "2026-11-01",
            "2026-11-04",
            [],
            "yahoo",
            "t2",
        )

    # `refresh_dividends` detects stale range and fails closed if orphan ex_dates exist.
    orphan_payload = _chart_payload(
        [
            ("2026-01-02", 100.0, 101.0, 99.0, 100.0, 1000),
            ("2026-01-05", 100.5, 102.0, 100.0, 101.0, 1000),
            ("2026-11-04", 110.0, 111.0, 109.0, 110.5, 1000),
        ],
        symbol="ETF_CONT",
        dividends={
            str(_epoch("2026-01-05")): {"date": _epoch("2026-01-05"), "amount": 0.50},
            # Non-bar ex_date inside coverage range must fail closed (never write coverage).
            str(_epoch("2026-06-06")): {"date": _epoch("2026-06-06"), "amount": 9.99},
        },
    )
    http_orphan = httpx.Client(
        base_url=yahoo.BASE_URL,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=orphan_payload)),
    )
    res_orphan = refresh.refresh_dividends(
        conn, http_orphan, ["ETF_CONT"], NOW, limiter=_fast_limiter()
    )
    assert len(res_orphan) == 1
    assert res_orphan[0].symbol == "DIV_ETF_CONT"
    assert res_orphan[0].status == "failed" and res_orphan[0].non_blocking is True
    # Original coverage must stay untouched (not extended over the orphan ex_date).
    assert store.get_dividend_coverage(conn, "ETF_CONT") == (
        "2026-01-02",
        "2026-01-05",
        "yahoo",
    )

    # Clean payload (all ex_dates match stored bars) succeeds and clamps synced_to <= bar_max
    # even when Yahoo already has a newer completed session (2026-11-05) ahead of Massive EOD.
    clean_payload = _chart_payload(
        [
            ("2026-01-02", 100.0, 101.0, 99.0, 100.0, 1000),
            ("2026-01-05", 100.5, 102.0, 100.0, 101.0, 1000),
            ("2026-11-04", 110.0, 111.0, 109.0, 110.5, 1000),
            ("2026-11-05", 109.0, 110.5, 108.5, 109.5, 1200),
        ],
        symbol="ETF_CONT",
        dividends={
            str(_epoch("2026-01-05")): {"date": _epoch("2026-01-05"), "amount": 0.50},
            str(_epoch("2026-11-04")): {"date": _epoch("2026-11-04"), "amount": 0.75},
            # Future ex_date (2026-11-05 > bar_max 2026-11-04) waits until Massive writes that bar!
            str(_epoch("2026-11-05")): {"date": _epoch("2026-11-05"), "amount": 1.00},
        },
    )
    http = httpx.Client(
        base_url=yahoo.BASE_URL,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=clean_payload)),
    )
    res = refresh.refresh_dividends(conn, http, ["ETF_CONT"], NOW, limiter=_fast_limiter())
    assert len(res) == 1 and res[0].status == "updated" and res[0].symbol == "DIV_ETF_CONT"
    assert store.get_dividends(conn, "ETF_CONT") == [
        ("2026-01-05", 0.50),
        ("2026-11-04", 0.75),
    ]
    # Clamped to bar_max ("2026-11-04"), NOT "2026-11-05", so 2026-11-05 ex_date is never lost!
    assert store.get_dividend_coverage(conn, "ETF_CONT") == (
        "2026-01-02",
        "2026-11-04",
        "yahoo",
    )


def test_massive_cross_window_pending_splits_clears_dividends(
    conn: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
):
    """Zero-overlap cross-window Massive split calibration must also clear stale dividends."""
    store.upsert_instrument(conn, "ETF_GAP", "etf", "Gap Split ETF")
    old_bars = [Bar("2024-01-02", 200.0, 202.0, 198.0, 200.0, 1000.0)]
    store.upsert_bars(conn, "ETF_GAP", old_bars, "massive", "t1")
    store.replace_dividends(
        conn, "ETF_GAP", "2024-01-02", "2024-01-02", [("2024-01-02", 2.00)], "yahoo", "t1"
    )
    conn.commit()

    monkeypatch.setattr(
        massive,
        "fetch_splits",
        lambda *a, **k: [yahoo.SplitEvent("2025-06-01", 2.0, 1.0, 2.0)],
    )
    new_window = [Bar("2026-11-04", 105.0, 106.0, 104.0, 105.5, 2000.0)]
    dummy_http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    res = massive_refresh._apply_massive_stock_bars(
        conn,
        dummy_http,
        "ETF_GAP",
        new_window,
        {b.date: b for b in old_bars},
        "2026-11-04",
        NOW,
        "2026-11-05T22:00:00+00:00",
        stock_limiter=None,
        sleeper=lambda _: None,
    )
    assert res.status == "revised"
    assert store.get_dividends(conn, "ETF_GAP") == []
    assert store.get_dividend_coverage(conn, "ETF_GAP") is None


def test_refresh_dividends_blocks_quarantined_scale_mismatch_and_protects_freshness(
    conn: sqlite3.Connection,
):
    """Quarantined symbols and Yahoo/local price-scale mismatches must fail closed without
    writing coverage, and `DIV_*` results must never touch `dataset_freshness` bars rows."""
    from app.data import freshness

    store.upsert_instrument(conn, "SPY", "etf", "SPY")
    store.upsert_instrument(conn, "QQQ", "etf", "QQQ")
    store.upsert_bars(
        conn, "SPY", [Bar("2026-11-04", 500.0, 505.0, 498.0, 502.0, 1e6)], "massive", "t"
    )
    store.upsert_bars(
        conn, "QQQ", [Bar("2026-11-04", 400.0, 405.0, 398.0, 402.0, 1e6)], "massive", "t"
    )
    # SPY is quarantined; QQQ has an existing bars error we verify dividend sync won't clobber.
    store.upsert_freshness(
        conn,
        dataset_key="SPY",
        dataset_group="bars",
        source="massive",
        as_of="2026-11-04",
        sla_sessions=1,
        state="quarantined",
        last_error="scale break",
        updated_at="2026-11-05T00:00:00+00:00",
    )
    store.upsert_freshness(
        conn,
        dataset_key="QQQ",
        dataset_group="bars",
        source="massive",
        as_of="2026-11-04",
        sla_sessions=1,
        state="stale",
        last_error="bars timeout",
        updated_at="2026-11-05T00:00:00+00:00",
    )
    conn.commit()

    # Yahoo returns 2x different price scale for QQQ (unhealed split mismatch).
    mismatched_qqq = _chart_payload(
        [("2026-11-04", 200.0, 202.5, 199.0, 201.0, 2_000_000)],
        symbol="QQQ",
        dividends={str(_epoch("2026-11-04")): {"date": _epoch("2026-11-04"), "amount": 0.50}},
    )
    http = httpx.Client(
        base_url=yahoo.BASE_URL,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=mismatched_qqq)),
    )
    res = refresh.refresh_dividends(conn, http, ["SPY", "QQQ"], NOW, limiter=_fast_limiter())
    by_key = {r.symbol: r for r in res}
    assert by_key["DIV_SPY"].status == "failed" and "隔离态" in (by_key["DIV_SPY"].message or "")
    assert by_key["DIV_QQQ"].status == "failed" and "复权基准" in (by_key["DIV_QQQ"].message or "")
    assert store.get_dividend_coverage(conn, "SPY") is None
    assert store.get_dividend_coverage(conn, "QQQ") is None

    # Passing DIV_* results through record_fetch_errors must NOT create DIV_* rows or clobber QQQ.
    freshness.record_fetch_errors(conn, res, NOW)
    fmap = store.list_freshness(conn)
    assert "DIV_SPY" not in fmap and "DIV_QQQ" not in fmap
    assert fmap["SPY"]["state"] == "quarantined"
    assert fmap["QQQ"]["state"] == "stale" and fmap["QQQ"]["last_error"] == "bars timeout"


def test_sync_yahoo_dividends_full_replace_clears_stale_on_orphan(conn: sqlite3.Connection):
    """After a full bar replacement, fail-closed dividend skip must still clear stale rows."""
    store.upsert_instrument(conn, "SPY", "etf", "SPY")
    store.replace_dividends(
        conn, "SPY", "2026-10-01", "2026-10-31", [("2026-10-15", 2.00)], "yahoo", "t0"
    )
    conn.commit()
    new_bars = [
        Bar("2026-11-03", 250.0, 252.0, 249.0, 251.0, 1e6),
        Bar("2026-11-05", 251.0, 253.0, 250.0, 252.0, 1e6),
    ]
    orphan_divs = [yahoo.DividendEvent(ex_date="2026-11-04", cash_amount=0.50)]
    refresh._sync_yahoo_dividends_in_tx(
        conn,
        "SPY",
        new_bars,
        orphan_divs,
        True,
        full_replace=True,
        fetched_at="t1",
        stored_bar_dates={b.date for b in new_bars},
    )
    conn.commit()
    assert store.get_dividends(conn, "SPY") == []
    assert store.get_dividend_coverage(conn, "SPY") is None


def test_refresh_dividends_rejects_zero_overlap_yahoo_payload(conn: sqlite3.Connection):
    """Yahoo bars sharing zero trading dates with local bars cannot verify scale -> fail closed."""
    store.upsert_instrument(conn, "SPY", "etf", "SPY")
    store.upsert_bars(
        conn,
        "SPY",
        [
            Bar("2026-11-03", 500.0, 505.0, 498.0, 502.0, 1e6),
            Bar("2026-11-05", 502.0, 506.0, 500.0, 504.0, 1e6),
        ],
        "massive",
        "t",
    )
    conn.commit()
    disjoint = _chart_payload(
        [("2026-11-04", 501.0, 505.0, 499.0, 503.0, 1_000_000)],
        symbol="SPY",
        dividends={},
    )
    http = httpx.Client(
        base_url=yahoo.BASE_URL,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=disjoint)),
    )
    res = refresh.refresh_dividends(conn, http, ["SPY"], NOW, limiter=_fast_limiter())
    assert len(res) == 1 and res[0].status == "failed" and "无重叠" in (res[0].message or "")
    assert store.get_dividend_coverage(conn, "SPY") is None
