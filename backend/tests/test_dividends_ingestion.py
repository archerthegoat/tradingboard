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

    # `refresh_dividends` detects stale range and syncs contiguously; orphan ex_dates dropped.
    payload = _chart_payload(
        [
            ("2026-01-02", 100.0, 101.0, 99.0, 100.0, 1000),
            ("2026-01-05", 100.5, 102.0, 100.0, 101.0, 1000),
            ("2026-11-04", 110.0, 111.0, 109.0, 110.5, 1000),
        ],
        symbol="ETF_CONT",
        dividends={
            str(_epoch("2026-01-05")): {"date": _epoch("2026-01-05"), "amount": 0.50},
            str(_epoch("2026-11-04")): {"date": _epoch("2026-11-04"), "amount": 0.75},
            # Non-bar ex_date must be dropped (fail-closed against orphan rows).
            str(_epoch("2026-06-06")): {"date": _epoch("2026-06-06"), "amount": 9.99},
        },
    )
    http = httpx.Client(
        base_url=yahoo.BASE_URL,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=payload)),
    )
    res = refresh.refresh_dividends(conn, http, ["ETF_CONT"], NOW, limiter=_fast_limiter())
    assert len(res) == 1 and res[0].status == "updated"
    assert store.get_dividends(conn, "ETF_CONT") == [
        ("2026-01-05", 0.50),
        ("2026-11-04", 0.75),
    ]
    assert store.get_dividend_coverage(conn, "ETF_CONT") == (
        "2026-01-02",
        "2026-11-04",
        "yahoo",
    )
